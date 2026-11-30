#!/usr/bin/env python3
"""Se ejecuta como root en un nodo propio, con la configuracion por stdin."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.request

STATE = Path('/var/lib/tienda-cloud')
CONFIG = Path('/etc/rancher/k3s/config.yaml')
BINARY = Path('/usr/local/bin/k3s')

def node_config(payload):
    node = payload['node']
    config = {
        'node-name': node['name'], 'node-ip': node['private_ip'],
        'node-external-ip': node['public_ip'], 'prefer-bundled-bin': True,
    }
    if payload['role'] == 'server':
        config.update({'advertise-address': node['private_ip'],
                       'tls-san': [node['public_ip']], 'write-kubeconfig-mode': '0600',
                       'secrets-encryption': True, 'agent-token-file': '/etc/rancher/k3s/agent-bootstrap-token'})
    elif payload['role'] == 'agent':
        config.update({'server': 'https://' + payload['server_private_ip'] + ':6443',
                       'token-file': '/etc/rancher/k3s/join-token'})
    else:
        raise ValueError('Rol de nodo invalido.')
    return config

def sha256_file(file):
    digest = hashlib.sha256()
    with file.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()

def download_verified(url, checksum, destination):
    with tempfile.NamedTemporaryFile(dir=str(destination.parent), delete=False) as output:
        temporary = Path(output.name)
    try:
        with urllib.request.urlopen(url, timeout=120) as response, temporary.open('wb') as output:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                output.write(block)
        if sha256_file(temporary) != checksum:
            raise RuntimeError('No coincide el SHA256 de la descarga oficial.')
        os.chmod(str(temporary), 0o755 if destination == BINARY else 0o600)
        os.replace(str(temporary), str(destination))
    finally:
        if temporary.exists():
            temporary.unlink()

def private_write(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=str(file.parent), delete=False) as output:
        output.write(data)
        temporary = output.name
    os.chmod(temporary, 0o600)
    os.replace(temporary, str(file))

def wait_server_ready(name, timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = subprocess.run([str(BINARY), 'kubectl', 'get', 'node', name, '-o', 'json'],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            if result.returncode == 0:
                node = json.loads(result.stdout)
                if any(item['type'] == 'Ready' and item['status'] == 'True'
                       for item in node.get('status', {}).get('conditions', [])):
                    return
        except (subprocess.TimeoutExpired, ValueError):
            pass
        time.sleep(3)
    raise RuntimeError('El servidor K3s no llego a Ready dentro del tiempo esperado.')


def wait_private_api_address(expected, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = subprocess.run([str(BINARY), 'kubectl', 'get', 'endpointslices', '-n', 'default',
                                 '-l', 'kubernetes.io/service-name=kubernetes', '-o', 'json'],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        if result.returncode == 0:
            document = json.loads(result.stdout)
            addresses = {address for item in document.get('items', [])
                         for endpoint in item.get('endpoints', []) for address in endpoint.get('addresses', [])}
            if addresses == {expected}:
                print('API interna anunciada por la IP privada: ' + expected, flush=True)
                return
        time.sleep(2)
    raise RuntimeError('La API interna no anuncio la IP privada esperada dentro del tiempo previsto.')


def validate_platform():
    if os.geteuid() != 0 or not Path('/var/lib/tienda-cloud-infra-ready').is_file():
        raise RuntimeError('Este instalador requiere root y una instancia preparada por nuestra infraestructura.')
    release = Path('/etc/os-release').read_text()
    if 'ID="amzn"' not in release and '\nID=amzn\n' not in '\n' + release:
        raise RuntimeError('Este primer bootstrap fue preparado para Amazon Linux 2023.')
    if 'VERSION_ID="2023"' not in release and '\nVERSION_ID=2023\n' not in '\n' + release:
        raise RuntimeError('Se esperaba Amazon Linux 2023.')
    enforcement = subprocess.run(['getenforce'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    if enforcement.returncode != 0 or enforcement.stdout.strip() not in ('Permissive', 'Disabled'):
        raise RuntimeError('Este bootstrap requiere revisar la politica SELinux antes de operar en modo enforcing. No se modifico SELinux.')


def main():
    os.umask(0o077)
    payload = json.load(sys.stdin)
    validate_platform()
    STATE.mkdir(parents=True, exist_ok=True)
    owner = STATE / 'k3s-owner.json'
    spec = payload['k3s']
    role = payload['role']
    service = 'k3s' if role == 'server' else 'k3s-agent'
    if CONFIG.exists() and not owner.exists():
        raise RuntimeError('Ya hay una configuracion K3s ajena a este bootstrap. No se reemplazo.')
    if owner.exists():
        previous = json.loads(owner.read_text())
        if previous != {'version': spec['version'], 'role': role}:
            raise RuntimeError('No se cambia de version o rol sobre un nodo ya instalado mediante este ayudante.')
    if BINARY.exists() and sha256_file(BINARY) != spec['binary_sha256']:
        raise RuntimeError('Ya hay un binario K3s diferente. Se requiere un procedimiento de actualizacion.')
    desired = node_config(payload)
    old = json.loads(CONFIG.read_text()) if CONFIG.exists() else None
    private_write(owner, json.dumps({'version': spec['version'], 'role': role}) + '\n')
    token_changed = False
    if role == 'server':
        token_file = CONFIG.parent / 'agent-bootstrap-token'
        if not token_file.exists():
            private_write(token_file, secrets.token_hex(32) + '\n')
    else:
        token = payload['join_token']
        if not token.startswith('K10') or '::' not in token or '\n' in token:
            raise RuntimeError('Se esperaba un token de union seguro que identifique la CA del servidor.')
        token_file = CONFIG.parent / 'join-token'
        token_changed = not token_file.exists() or token_file.read_text().strip() != token
        private_write(token_file, token + '\n')
    active = subprocess.run(['systemctl', 'is-active', '--quiet', service]).returncode == 0
    if old == desired and active and not token_changed:
        if role == 'server':
            wait_private_api_address(payload['node']['private_ip'])
        print('Nodo ya configurado: ' + payload['node']['name'], flush=True)
        return
    private_write(CONFIG, json.dumps(desired, indent=2) + '\n')
    if not BINARY.exists():
        BINARY.parent.mkdir(parents=True, exist_ok=True)
        print('Descargando K3s ' + spec['version'] + ' con SHA256 fijado...', flush=True)
        download_verified(spec['binary_url'], spec['binary_sha256'], BINARY)
    installer = STATE / 'install-k3s.sh'
    download_verified(spec['installer_url'], spec['installer_sha256'], installer)
    environment = os.environ.copy()
    environment.update({'INSTALL_K3S_SKIP_DOWNLOAD': 'true', 'INSTALL_K3S_SKIP_START': 'true',
                        'INSTALL_K3S_EXEC': role, 'INSTALL_K3S_VERSION': spec['version']})
    subprocess.run(['sh', str(installer)], env=environment, check=True)
    private_write(owner, json.dumps({'version': spec['version'], 'role': role}) + '\n')
    subprocess.run(['systemctl', 'enable', service], check=True)
    subprocess.run(['systemctl', 'restart', service], check=True, timeout=300)
    if role == 'server':
        wait_server_ready(payload['node']['name'])
        wait_private_api_address(payload['node']['private_ip'])
        if old is not None and old.get('advertise-address') != desired['advertise-address']:
            # Libera el backoff del controlador que no podia alcanzar la API anterior.
            subprocess.run([str(BINARY), 'kubectl', 'rollout', 'restart',
                            'deployment/local-path-provisioner', '-n', 'kube-system'], check=True, timeout=60)
    print('K3s configurado: ' + payload['node']['name'], flush=True)

if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error de bootstrap: ' + str(error), file=sys.stderr)
        sys.exit(1)
