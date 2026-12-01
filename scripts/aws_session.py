#!/usr/bin/env python3
"""Planifica o levanta una sesion completa reutilizando los ayudantes de Tienda Cloud."""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from aws_k3s import ROOT, aws_read
from aws_web import public_cidr

BASE_RESOURCES = {
    'aws_vpc.project', 'aws_subnet.public', 'aws_internet_gateway.project',
    'aws_route_table.public', 'aws_route.internet', 'aws_route_table_association.public',
    'aws_security_group.nodes', 'aws_security_group.server',
    'aws_vpc_security_group_egress_rule.outbound',
    'aws_vpc_security_group_ingress_rule.api_nodes', 'aws_vpc_security_group_ingress_rule.kubelet',
    'aws_vpc_security_group_ingress_rule.flannel', 'aws_instance.server',
}
RULE_ADDRESS = r'aws_vpc_security_group_ingress_rule\.(ssh|api_admin|web|web_https)\["[0-9./]+"\]'


def private_write(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(file.parent), delete=False) as stream:
        stream.write(data)
        temporary = stream.name
    os.chmod(temporary, 0o600)
    os.replace(temporary, str(file))


def openssl_fingerprint(key, algorithm):
    # El DER privado viaja directamente entre procesos, nunca se imprime ni se guarda.
    if algorithm == 'sha1':
        source = ['openssl', 'pkcs8', '-in', str(key), '-topk8', '-nocrypt', '-outform', 'DER']
        octets = 20
    elif algorithm == 'md5':
        source = ['openssl', 'rsa', '-in', str(key), '-pubout', '-outform', 'DER']
        octets = 16
    else:
        raise ValueError('Algoritmo de huella no previsto.')
    producer = subprocess.Popen(source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        result = subprocess.run(['openssl', algorithm, '-c'], stdin=producer.stdout,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        producer.stdout.close()
        producer.wait(timeout=30)
        if producer.returncode or result.returncode:
            raise RuntimeError('No se pudo calcular la huella de la PEM. Revisa el archivo de la sesion.')
        match = re.search(r'([a-fA-F0-9]{2}(?::[a-fA-F0-9]{2}){' + str(octets - 1) + r'})\s*$', result.stdout.decode())
        if not match:
            raise RuntimeError('OpenSSL no devolvio una huella valida.')
        return match.group(1).lower()
    finally:
        if producer.poll() is None:
            producer.kill()
            producer.wait()
        if not producer.stdout.closed:
            producer.stdout.close()


def key_fingerprints(key):
    result = subprocess.run(['ssh-keygen', '-y', '-P', '', '-f', str(key)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if result.returncode:
        raise RuntimeError('La PEM no se pudo leer en modo automatico. Usa la clave completa de la sesion actual.')
    fields = result.stdout.decode().split()
    if len(fields) < 2:
        raise ValueError('No se obtuvo una clave publica valida.')
    if fields[0] == 'ssh-rsa':
        if not shutil.which('openssl'):
            raise RuntimeError('Hace falta OpenSSL para comparar esta clave RSA con AWS.')
        return {openssl_fingerprint(key, 'sha1'), openssl_fingerprint(key, 'md5')}
    if fields[0] == 'ssh-ed25519':
        blob = base64.b64decode(fields[1], validate=True)
        digest = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')
        return {digest, 'SHA256:' + digest}
    raise ValueError('Este flujo admite claves EC2 RSA o ED25519.')


def normalize_fingerprint(value):
    value = value.strip().rstrip('=')
    return value.lower() if re.fullmatch(r'[a-fA-F0-9]{2}(?::[a-fA-F0-9]{2})+', value) else value


def select_key_pair(pairs, fingerprints, requested=None):
    fingerprints = {normalize_fingerprint(value) for value in fingerprints}
    matches = [pair['KeyName'] for pair in pairs if (not requested or pair['KeyName'] == requested)
               and normalize_fingerprint(pair.get('KeyFingerprint', '')) in fingerprints]
    if len(matches) != 1:
        raise ValueError('La PEM no identifica un unico par de claves de esta sesion. '
                         'Actualizala desde Cloud Access; si hay nombres duplicados para la misma clave, indica --key-pair.')
    name = matches[0]
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,255}', name):
        raise ValueError('Nombre de par de claves no previsto.')
    return name


def ensure_tracked_vpcs(vpcs, state_file, account):
    tracked = set()
    if state_file.exists():
        state = json.loads(state_file.read_text())
        for resource in state.get('resources', []):
            if resource.get('type') == 'aws_vpc' and resource.get('name') == 'project':
                for instance in resource.get('instances', []):
                    attributes = instance.get('attributes', {})
                    if attributes.get('owner_id') not in (None, account):
                        raise ValueError('El estado local pertenece a otra cuenta. No se reutilizo.')
                    if attributes.get('id'):
                        tracked.add(attributes['id'])
    live = {item['VpcId'] for item in vpcs}
    if live - tracked:
        raise ValueError('Hay una VPC de Tienda Cloud sin su estado local. Restaura el respaldo actual antes de continuar; no se crearon recursos.')


def validate_session_plan(plan):
    resources = plan.get('planned_values', {}).get('root_module', {}).get('resources', [])
    vpcs = [item for item in resources if item['address'] == 'aws_vpc.project']
    if len(vpcs) != 1 or vpcs[0].get('values', {}).get('tags_all', {}).get('Project') != 'tienda-cloud':
        raise ValueError('El plan no identifica la VPC propia de Tienda Cloud.')
    changes = 0
    for resource in plan.get('resource_changes', []):
        actions = resource['change']['actions']
        if actions == ['no-op'] or (resource.get('mode') == 'data' and actions == ['read']):
            continue
        address = resource['address']
        rule = re.fullmatch(RULE_ADDRESS, address)
        if address not in BASE_RESOURCES and not rule and not re.fullmatch(r'aws_instance\.workers\[[01]\]', address):
            raise ValueError('El plan cambia un recurso fuera de la base prevista.')
        if 'delete' in actions and not rule:
            raise ValueError('El plan elimina o reemplaza infraestructura existente. Revisalo antes de aplicar; el ayudante se detuvo.')
        if any(action not in ('create', 'update', 'delete') for action in actions):
            raise ValueError('El plan contiene una accion no prevista.')
        changes += 1
    return changes


def backup_session(root=ROOT):
    terraform = root / 'output/tools/terraform/terraform'
    result = subprocess.run([str(terraform), '-chdir=' + str(root / 'infra/aws-lab'), 'state', 'pull'],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if result.returncode:
        raise RuntimeError('No se pudo respaldar el estado de Terraform.')
    document = json.loads(result.stdout)
    if document.get('version') != 4 or not document.get('lineage'):
        raise ValueError('El estado exportado no tiene el formato esperado.')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    archive = root / 'output/aws/backups' / stamp
    private_write(archive / 'terraform-estado.json', result.stdout)
    private_write(root.parent / 'terraform-estado.json', result.stdout)
    summary = root / 'output/aws/deploy-summary.json'
    if summary.exists():
        data = summary.read_bytes()
        json.loads(data)
        private_write(archive / 'resumen-despliegue.json', data)
        private_write(root.parent / 'resumen-despliegue.json', data)
    print('Respaldo privado del estado preparado. Los archivos de descarga estan en work, fuera de tienda-cloud.', flush=True)


def region_for_session(explicit=None):
    if explicit:
        value = explicit
    elif os.environ.get('AWS_REGION') or os.environ.get('AWS_DEFAULT_REGION'):
        value = os.environ.get('AWS_REGION') or os.environ['AWS_DEFAULT_REGION']
    else:
        configured = subprocess.run(['aws', 'configure', 'get', 'region'], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, universal_newlines=True, timeout=15)
        value = configured.stdout.strip() or 'us-east-1'
    if not re.fullmatch(r'[a-z]{2}-[a-z]+-[0-9]+', value):
        raise ValueError('Region de AWS no valida.')
    return value


@contextmanager
def session_lock():
    import fcntl
    directory = ROOT / 'output/aws'
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'session.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Otro proceso esta preparando esta misma sesion.') from None
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', default=str(Path.home() / 'sesion-actual.pem'))
    parser.add_argument('--key-pair')
    parser.add_argument('--region')
    parser.add_argument('--web-ip', help='IPv4 publica de tu computadora; habilita la demo solo desde su /32')
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument('--apply', action='store_true', help='Aplicar el plan e instalar y comprobar la tienda')
    operation.add_argument('--backup', action='store_true', help='Solo exportar estado y resumen, sin consultar AWS')
    args = parser.parse_args()
    if sys.platform != 'linux':
        raise RuntimeError('Ejecuta este ayudante en la terminal Linux del laboratorio.')
    with session_lock():
        if args.backup:
            backup_session()
            return
        for tool in ('aws', 'bash', 'ssh', 'ssh-keygen', 'ssh-keyscan'):
            if not shutil.which(tool):
                raise RuntimeError('Falta la herramienta ' + tool + '.')
        if args.web_ip:
            public_cidr(args.web_ip)
        key = Path(args.key).expanduser().resolve()
        if not key.is_file():
            raise ValueError('Crea sesion-actual.pem en work con la PEM completa de esta sesion, o indica --key.')
        os.chmod(str(key), 0o600)
        region = region_for_session(args.region)
        print('[1/6] Verificando sesion de AWS y correspondencia de la PEM...', flush=True)
        identity = aws_read(region, 'sts', 'get-caller-identity')
        account = identity['Account']
        if not re.fullmatch(r'[0-9]{12}', account):
            raise ValueError('La cuenta no tiene el formato esperado.')
        pairs = aws_read(region, 'ec2', 'describe-key-pairs')['KeyPairs']
        selected = select_key_pair(pairs, key_fingerprints(key), args.key_pair)
        print('PEM verificada contra el par de claves ' + selected + '.', flush=True)
        vpcs = aws_read(region, 'ec2', 'describe-vpcs', '--filters',
                        'Name=tag:Project,Values=tienda-cloud', 'Name=tag:ManagedBy,Values=Terraform')['Vpcs']
        ensure_tracked_vpcs(vpcs, ROOT / 'output/aws/state' / account / 'terraform.tfstate', account)
        environment = dict(os.environ, AWS_REGION=region, AWS_DEFAULT_REGION=region, AWS_PAGER='')
        print('[2/6] Preparando el plan de infraestructura...', flush=True)
        subprocess.run(['bash', str(ROOT / 'scripts/aws-lab-plan.sh'), selected], cwd=str(ROOT), env=environment, check=True)
        terraform = ROOT / 'output/tools/terraform/terraform'
        base = [str(terraform), '-chdir=' + str(ROOT / 'infra/aws-lab')]
        plan = ROOT / 'output/aws/plan.tfplan'
        rendered = subprocess.run(base + ['show', '-json', str(plan)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        validate_session_plan(json.loads(rendered.stdout))
        if not args.apply:
            print('Plan comprobado. Para aplicar y continuar, repeti el comando agregando --apply.', flush=True)
            return
        try:
            subprocess.run(base + ['apply', '-input=false', '-no-color', str(plan)], check=True)
            print('[3/6] Configurando y comprobando Kubernetes...', flush=True)
            subprocess.run([sys.executable, str(ROOT / 'scripts/aws_k3s.py'), '--key', str(key)], cwd=str(ROOT), env=environment, check=True)
            print('[4/6] Desplegando la tienda y comprobando el pedido...', flush=True)
            subprocess.run([sys.executable, str(ROOT / 'scripts/aws_deploy.py'), '--key', str(key)], cwd=str(ROOT), env=environment, check=True)
            print('[5/6] Preparando y comprobando HTTPS de laboratorio...', flush=True)
            subprocess.run([sys.executable, str(ROOT / 'scripts/aws_tls.py'), '--key', str(key), '--action', 'install'], cwd=str(ROOT), env=environment, check=True)
            if args.web_ip:
                print('[6/6] Habilitando HTTPS desde la IP de tu computadora...', flush=True)
                subprocess.run([sys.executable, str(ROOT / 'scripts/aws_web.py'), args.web_ip, '--apply'], cwd=str(ROOT), env=environment, check=True)
            else:
                print('[6/6] Chequeo interno terminado. No se solicito acceso web nuevo.', flush=True)
        finally:
            failed = sys.exc_info()[0] is not None
            try:
                backup_session()
            except Exception:
                print('No se pudo completar el respaldo automatico. Revisa output/aws y ejecuta --backup antes de cerrar.', file=sys.stderr)
                if not failed:
                    raise RuntimeError('El entorno se preparo, pero falta guardar el respaldo.') from None


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error de sesion: ' + str(error), file=sys.stderr)
        sys.exit(1)
