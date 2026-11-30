#!/usr/bin/env python3
"""Instala K3s en el inventario propio de Terraform desde la terminal del lab."""
import argparse
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
READ_ACTIONS = {('sts', 'get-caller-identity'), ('ec2', 'describe-instances'), ('ec2', 'get-console-output'),
                ('ec2', 'describe-key-pairs'), ('ec2', 'describe-vpcs')}


class MissingConsoleFingerprint(ValueError):
    """El registro aun no contiene una huella reconocible; se puede reintentar."""


def console_fingerprint(output):
    text = output or ''
    if 'ED25519' not in text:
        try:
            text = base64.b64decode(text, validate=True).decode('utf-8', errors='replace')
        except (ValueError, UnicodeError):
            pass
    matches = set(re.findall(r'\b(SHA256:[A-Za-z0-9+/]{43})\s+[^\n]*\(ED25519\)', text))
    if not matches:
        raise MissingConsoleFingerprint('No se encontro una huella ED25519 en el registro de AWS.')
    if len(matches) != 1:
        raise ValueError('El registro de AWS contiene huellas ED25519 diferentes. Revisa la identidad de la instancia.')
    return next(iter(matches))


def verified_keyscan(output, expected):
    for line in output.splitlines():
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        if len(parts) != 3 or parts[1] != 'ssh-ed25519':
            continue
        try:
            blob = base64.b64decode(parts[2], validate=True)
            size = struct.unpack('>I', blob[:4])[0]
            algorithm = blob[4:4 + size]
            key_size = struct.unpack('>I', blob[4 + size:8 + size])[0]
            if algorithm != b'ssh-ed25519' or key_size != 32 or len(blob) != 8 + size + key_size:
                continue
        except (ValueError, struct.error):
            continue
        actual = 'SHA256:' + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')
        if actual != expected:
            raise ValueError('La huella de red no coincide con la publicada por AWS. No se realizo la conexion.')
        return parts[1] + ' ' + parts[2]
    raise ValueError('No se pudo obtener una clave ED25519 valida del servidor.')


def secure_join_token(token):
    if not re.fullmatch(r'K10[a-f0-9]{64}::[^\s]+', token or ''):
        raise ValueError('El servidor no devolvio un token de union ligado a su CA.')
    return token


def aws_error_detail(stderr, returncode):
    # Se reconocen causas conocidas sin volcar cuerpos de respuesta ni credenciales.
    match = re.search(r'An error occurred \(([A-Za-z0-9_.-]+)\)', stderr)
    if match:
        return match.group(1) + '. Revisa la sesion o los permisos de esa operacion'
    if re.search(r'Unknown (?:options|arguments):.*--latest', stderr, re.IGNORECASE):
        return 'la version de AWS CLI no reconoce --latest'
    if 'Unable to locate credentials' in stderr:
        return 'AWS CLI no encontro credenciales para la sesion'
    if 'Could not connect to the endpoint URL' in stderr:
        return 'no se pudo conectar al endpoint de AWS'
    if 'SSL validation failed' in stderr or 'CERTIFICATE_VERIFY_FAILED' in stderr:
        return 'fallo la validacion del certificado HTTPS de AWS'
    if 'Could not connect to proxy URL' in stderr:
        return 'no se pudo conectar al proxy configurado'
    if 'codec can' in stderr and 'decode' in stderr:
        return 'AWS CLI no pudo decodificar la respuesta de consola'
    return ('codigo ' + str(returncode) + '. El motivo no se pudo clasificar; '
            'ejecuta la misma consulta directamente para ver el error original (sin --debug)')


def aws_read(region, service, operation, *arguments):
    if (service, operation) not in READ_ACTIONS:
        raise ValueError('Este bootstrap no permite crear ni borrar recursos mediante AWS CLI.')
    result = subprocess.run(['aws', '--region', region, '--output', 'json', service, operation] + list(arguments),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                            env=dict(os.environ, AWS_PAGER=''), timeout=90)
    if result.returncode:
        raise RuntimeError('AWS ' + operation + ' fallo: ' + aws_error_detail(result.stderr, result.returncode) + '.')
    return json.loads(result.stdout)


def ssh_command(node, key, hosts, remote_command):
    return ['ssh', '-F', '/dev/null', '-i', str(key), '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
            '-o', 'ConnectTimeout=10', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'GlobalKnownHostsFile=/dev/null', '-o', 'UserKnownHostsFile=' + str(hosts),
            '-o', 'HostKeyAlias=tienda-cloud-' + node['instance_id'],
            'ec2-user@' + node['public_ip'], remote_command]


def remote_call(node, key, hosts, command, payload=None, capture=False, timeout=600):
    data = json.dumps(payload).encode() if payload is not None else None
    result = subprocess.run(ssh_command(node, key, hosts, command), input=data,
                            stdout=subprocess.PIPE if capture else None,
                            stderr=subprocess.PIPE if capture else None, timeout=timeout)
    if result.returncode:
        raise RuntimeError('SSH o el comando remoto fallo en ' + node['name'] + ' (codigo ' + str(result.returncode) + ').')
    return result.stdout.decode().strip() if capture else None


def validate_inventory(inventory, descriptions):
    nodes = [dict(inventory['server'], role='server')] + [dict(node, role='agent') for node in inventory['workers']]
    ids = [node['instance_id'] for node in nodes]
    if len(ids) != len(set(ids)) or not all(re.fullmatch(r'i-[a-f0-9]{8,17}', value) for value in ids):
        raise ValueError('El inventario contiene IDs de instancia invalidos o repetidos.')
    actual = {instance['InstanceId']: instance for reservation in descriptions['Reservations'] for instance in reservation['Instances']}
    for node in nodes:
        instance = actual.get(node['instance_id'])
        if not instance or instance['State']['Name'] != 'running':
            raise ValueError('Una instancia del inventario no esta en ejecucion.')
        tags = {item['Key']: item['Value'] for item in instance.get('Tags', [])}
        expected_role = 'server' if node['role'] == 'server' else 'worker'
        if tags.get('Project') != 'tienda-cloud' or tags.get('ManagedBy') != 'Terraform' or tags.get('Role') != expected_role:
            raise ValueError('Una instancia no pertenece al proyecto o tiene un rol diferente.')
        if instance.get('PublicIpAddress') != node['public_ip'] or instance['PrivateIpAddress'] != node['private_ip']:
            raise ValueError('Cambio una IP desde el ultimo output de Terraform. Actualiza el inventario.')
        ipaddress.IPv4Address(node['public_ip'])
        ipaddress.IPv4Address(node['private_ip'])
        node['name'] = tags.get('Name', '')
        pattern = r'tienda-cloud-lab-server' if node['role'] == 'server' else r'tienda-cloud-lab-worker-[0-9]+'
        if not re.fullmatch(pattern, node['name']):
            raise ValueError('Nombre de nodo inesperado.')
    return nodes


def pinned_host_key(region, node, wait_seconds=360):
    deadline = time.monotonic() + wait_seconds
    next_notice = 0
    waiting_for = 'console'
    while time.monotonic() < deadline:
        # El registro de arranque puede tardar en publicarse. No se omite su validacion.
        log = aws_read(region, 'ec2', 'get-console-output', '--instance-id', node['instance_id'])
        try:
            expected = console_fingerprint(log.get('Output'))
        except MissingConsoleFingerprint:
            waiting_for = 'console'
            now = time.monotonic()
            if now >= next_notice:
                print('Esperando la huella SSH en AWS para ' + node['name'] + '...', flush=True)
                next_notice = now + 30
            time.sleep(min(5, max(0, deadline - time.monotonic())))
            continue
        scan = subprocess.run(['ssh-keyscan', '-T', '5', '-t', 'ed25519', node['public_ip']],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=15)
        if not scan.stdout:
            waiting_for = 'ssh'
            time.sleep(min(5, max(0, deadline - time.monotonic())))
            continue
        # Una discrepancia o huellas ambiguas fallan inmediatamente; no se acepta otra clave.
        return verified_keyscan(scan.stdout, expected), expected
    if waiting_for == 'console':
        raise RuntimeError('No se obtuvo una huella ED25519 en la salida de AWS dentro del plazo para ' +
                           node['name'] + '. Las instancias se conservaron. Revisa el registro del sistema y repeti el ayudante.')
    raise RuntimeError('SSH no respondio a tiempo en ' + node['name'] + '.')


def connection_context(key_argument):
    if sys.platform != 'linux':
        raise RuntimeError('Ejecuta este ayudante en la terminal Linux del laboratorio.')
    for tool in ('aws', 'ssh', 'ssh-keyscan'):
        if not shutil.which(tool):
            raise RuntimeError('Falta la herramienta ' + tool + '.')
    key = Path(key_argument).expanduser().resolve()
    if not key.is_file():
        raise RuntimeError('No se encontro la clave privada. Indica su ruta con --key, sin copiar su contenido.')
    os.chmod(str(key), 0o600)
    state = ROOT / 'output/aws'
    state.mkdir(parents=True, exist_ok=True)
    values = json.loads((state / 'session.tfvars.json').read_text())
    terraform = ROOT / 'output/tools/terraform/terraform'
    result = subprocess.run([str(terraform), '-chdir=' + str(ROOT / 'infra/aws-lab'), 'output', '-json', 'inventory'],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
    if result.returncode:
        raise RuntimeError('No se pudo leer el inventario aplicado de Terraform.')
    inventory = json.loads(result.stdout)
    region = inventory['region']
    caller = aws_read(region, 'sts', 'get-caller-identity')
    if caller['Account'] != values['expected_account_id'] or region != values['region']:
        raise ValueError('La sesion no corresponde a la cuenta o region del plan.')
    ids = [inventory['server']['instance_id']] + [node['instance_id'] for node in inventory['workers']]
    descriptions = aws_read(region, 'ec2', 'describe-instances', '--instance-ids', *ids)
    nodes = validate_inventory(inventory, descriptions)
    hosts = state / 'known_hosts'
    identities = []
    entries = []
    for node in nodes:
        material, fingerprint = pinned_host_key(region, node)
        entries.append('tienda-cloud-' + node['instance_id'] + ' ' + material)
        identities.append({'instance_id': node['instance_id'], 'public_ip': node['public_ip'], 'fingerprint': fingerprint})
        print('Identidad SSH verificada con AWS: ' + node['name'], flush=True)
    hosts.write_text('\n'.join(entries) + '\n')
    os.chmod(str(hosts), 0o600)
    (state / 'ssh-identities.json').write_text(json.dumps(identities, indent=2) + '\n')
    return {'region': region, 'nodes': nodes, 'key': key, 'hosts': hosts, 'state': state}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', default=str(Path.home() / '.ssh/labsuser.pem'))
    args = parser.parse_args()
    connection = connection_context(args.key)
    region, nodes = connection['region'], connection['nodes']
    key, hosts, state = connection['key'], connection['hosts'], connection['state']
    spec = json.loads((ROOT / 'infra/tools.lock.json').read_text())['k3s']
    installer = (ROOT / 'scripts/remote/aws_k3s_node.py').read_text()
    command = 'sudo -n python3 -c ' + shlex.quote(installer)
    server = nodes[0]
    print('[1/3] Instalando el servidor K3s...', flush=True)
    remote_call(server, key, hosts, command, {'role': 'server', 'node': server, 'k3s': spec})
    token = secure_join_token(remote_call(server, key, hosts,
        'sudo -n cat /var/lib/rancher/k3s/server/agent-token', capture=True, timeout=30))
    try:
        print('[2/3] Uniendo los workers por la red privada...', flush=True)
        for node in nodes[1:]:
            remote_call(node, key, hosts, command, {'role': 'agent', 'node': node, 'k3s': spec,
                        'server_private_ip': server['private_ip'], 'join_token': token})
    finally:
        token = None
    print('[3/3] Comprobando los nodos...', flush=True)
    for node in nodes:
        remote_call(server, key, hosts, 'sudo -n k3s kubectl wait --for=create node/' + node['name'] + ' --timeout=240s')
        remote_call(server, key, hosts, 'sudo -n k3s kubectl wait --for=condition=Ready node/' + node['name'] + ' --timeout=240s')
    remote_call(server, key, hosts, 'sudo -n k3s kubectl get nodes -o wide')
    status = json.loads(remote_call(server, key, hosts, 'sudo -n k3s kubectl get nodes -o json', capture=True))
    summary = {'k3s_version': spec['version'], 'region': region, 'nodes': [
        {'name': item['metadata']['name'], 'uid': item['metadata']['uid'],
         'kubelet_version': item['status']['nodeInfo']['kubeletVersion'],
         'ready': any(condition['type'] == 'Ready' and condition['status'] == 'True' for condition in item['status']['conditions'])}
        for item in status['items']]}
    (state / 'k3s-status.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('Kubernetes listo. Evidencia sin credenciales: output/aws/k3s-status.json', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error: ' + str(error), file=sys.stderr)
        sys.exit(1)
