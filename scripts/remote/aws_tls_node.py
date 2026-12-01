#!/usr/bin/env python3
"""Certificado de laboratorio y terminacion TLS en el Traefik propio de K3s."""
import base64
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
import re
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse

STATE = Path('/var/lib/tienda-cloud/tls')
PUBLIC_FILES = ('deploy/tls/traefik-config.json', 'deploy/tls/default-store.json')
LABELS = {'app.kubernetes.io/managed-by': 'tienda-cloud-bootstrap', 'app.kubernetes.io/part-of': 'tienda-cloud'}
NAMESPACE = 'kube-system'
SECRET = 'tienda-cloud-tls'
ARGUMENTS = ['--entryPoints.web.http.redirections.entryPoint.to=websecure',
             '--entryPoints.web.http.redirections.entryPoint.scheme=https',
             '--entryPoints.web.http.redirections.entryPoint.permanent=true']


def private_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(path.parent), delete=False) as stream:
        stream.write(content)
        temporary = stream.name
    os.chmod(temporary, 0o600)
    os.replace(temporary, str(path))


def public_ip(value):
    address = ipaddress.IPv4Address(value)
    if not address.is_global or address.is_multicast:
        raise ValueError('Se requiere la IPv4 publica verificada del servidor.')
    return str(address)


def configuration(files):
    if set(files) != set(PUBLIC_FILES):
        raise ValueError('El paquete TLS contiene archivos no previstos.')
    values = [json.loads(files[name]) for name in PUBLIC_FILES]
    expected = [
        {'apiVersion': 'helm.cattle.io/v1', 'kind': 'HelmChartConfig',
         'metadata': {'name': 'traefik', 'namespace': NAMESPACE, 'labels': LABELS},
         'spec': {'valuesContent': json.dumps({'additionalArguments': ARGUMENTS}, indent=2)}},
        {'apiVersion': 'traefik.io/v1alpha1', 'kind': 'TLSStore',
         'metadata': {'name': 'default', 'namespace': NAMESPACE, 'labels': LABELS},
         'spec': {'defaultCertificate': {'secretName': SECRET}}},
    ]
    if values != expected:
        raise ValueError('La configuracion TLS no coincide con el alcance revisado.')
    return values


def kube(arguments, document=None):
    result = subprocess.run(['k3s', 'kubectl', '--request-timeout=20s'] + arguments,
                            input=json.dumps(document).encode() if document is not None else None,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=35)
    if result.returncode:
        raise RuntimeError('kubectl fallo en el paso TLS ' + ' '.join(arguments[:3]) + '; no se imprimen Secrets.')
    return result.stdout.decode().strip()


def get(kind, name):
    text = kube(['get', kind, name, '-n', NAMESPACE, '--ignore-not-found', '-o', 'json'])
    return json.loads(text) if text else None


def owned(resource):
    actual = resource.get('metadata', {}).get('labels', {})
    return all(actual.get(key) == value for key, value in LABELS.items())


def ensure_platform_ownership(documents):
    stores = json.loads(kube(['get', 'tlsstores.traefik.io', '--all-namespaces', '-o', 'json']))['items']
    for resource in stores:
        metadata = resource['metadata']
        if metadata['name'] == 'default' and (metadata.get('namespace') != NAMESPACE or not owned(resource)):
            raise RuntimeError('Ya existe un TLSStore default ajeno; no se reemplazo.')
    for document in documents:
        resource = get(document['kind'], document['metadata']['name'])
        if resource and (not owned(resource) or resource.get('spec') != document['spec']):
            raise RuntimeError('Existe una configuracion de Traefik distinta; no se sobrescribio.')
    secret = get('secret', SECRET)
    if secret and not owned(secret):
        raise RuntimeError('El Secret TLS existente no pertenece al ayudante.')
    return secret


def openssl(arguments, data=None, check=True):
    result = subprocess.run(['openssl'] + arguments, input=data,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if check and result.returncode:
        raise RuntimeError('OpenSSL no pudo comprobar o preparar el certificado; no se imprime la clave.')
    return result


def certificate_info(path):
    pem = path.read_text()
    if not re.fullmatch(r'-----BEGIN CERTIFICATE-----\n(?:[A-Za-z0-9+/=]+\n)+-----END CERTIFICATE-----\n?', pem):
        raise ValueError('Se esperaba un unico certificado publico PEM.')
    der = ssl.PEM_cert_to_DER_cert(pem)
    expires = openssl(['x509', '-in', str(path), '-noout', '-enddate']).stdout.decode().strip()
    return {'certificate_sha256': hashlib.sha256(der).hexdigest(), 'expires': expires.removeprefix('notAfter=')}


def ensure_certificate(address, existing_secret):
    address = public_ip(address)
    STATE.mkdir(parents=True, exist_ok=True)
    os.chmod(str(STATE), 0o700)
    cert, key, owner = STATE / 'server.crt', STATE / 'server.key', STATE / 'owner.json'
    paths = (cert, key, owner)
    if any(path.is_symlink() for path in paths):
        raise RuntimeError('Los archivos TLS no deben ser enlaces simbolicos.')
    present = [path.exists() for path in paths]
    if any(present) and not all(present):
        raise RuntimeError('El estado TLS esta incompleto; no se reemplazaron claves.')
    if existing_secret and not all(present):
        raise RuntimeError('Existe un Secret sin sus archivos privados; no se cambio la identidad TLS.')
    if all(present):
        metadata = json.loads(owner.read_text())
        info = certificate_info(cert)
        if metadata.get('version') != 1 or metadata.get('certificate_sha256') != info['certificate_sha256']:
            raise RuntimeError('La identidad del certificado guardado no coincide con su registro.')
        cert_public = openssl(['x509', '-in', str(cert), '-pubkey', '-noout']).stdout
        cert_der = openssl(['pkey', '-pubin', '-outform', 'DER'], cert_public).stdout
        key_der = openssl(['pkey', '-in', str(key), '-pubout', '-outform', 'DER']).stdout
        if cert_der != key_der:
            raise RuntimeError('La clave privada no corresponde al certificado guardado.')
        if existing_secret:
            expected = {'tls.crt': base64.b64encode(cert.read_bytes()).decode(),
                        'tls.key': base64.b64encode(key.read_bytes()).decode()}
            if existing_secret.get('type') != 'kubernetes.io/tls' or existing_secret.get('data') != expected:
                raise RuntimeError('El Secret TLS difiere de los archivos propios; no se reemplazo.')
        reusable = metadata.get('public_ip') == address and openssl(
            ['x509', '-in', str(cert), '-noout', '-checkip', address, '-checkend', '86400'], check=False).returncode == 0
        if reusable:
            return cert, key
    with tempfile.TemporaryDirectory(dir=str(STATE)) as directory:
        new_cert, new_key = Path(directory) / 'server.crt', Path(directory) / 'server.key'
        openssl(['req', '-x509', '-newkey', 'rsa:3072', '-sha256', '-nodes', '-days', '7',
                 '-keyout', str(new_key), '-out', str(new_cert), '-subj', '/CN=Tienda Cloud laboratorio',
                 '-addext', 'subjectAltName=IP:' + address,
                 '-addext', 'basicConstraints=critical,CA:FALSE',
                 '-addext', 'keyUsage=critical,digitalSignature,keyEncipherment',
                 '-addext', 'extendedKeyUsage=serverAuth'])
        openssl(['verify', '-CAfile', str(new_cert), str(new_cert)])
        info = certificate_info(new_cert)
        private_write(key, new_key.read_bytes())
        private_write(cert, new_cert.read_bytes())
        private_write(owner, (json.dumps({'version': 1, 'public_ip': address, **info}) + '\n').encode())
    return cert, key


def read_http(connection, path, host):
    try:
        connection.request('GET', path, headers={'Host': host})
        response = connection.getresponse()
        body = response.read(1024 * 1024)
        return response.status, dict(response.getheaders()), body
    finally:
        connection.close()


def check_endpoints(address, private_address, cert, secure_port=443, plain_port=80):
    address = public_ip(address)
    ipaddress.IPv4Address(private_address)
    context = ssl.create_default_context(cafile=str(cert))
    routes = []
    for path in ('/', '/health', '/api/products'):
        connection = http.client.HTTPConnection(address, secure_port, timeout=6)
        raw_socket = socket.create_connection((private_address, secure_port), timeout=6)
        try:
            connection.sock = context.wrap_socket(raw_socket, server_hostname=address)
        except Exception:
            raw_socket.close()
            raise
        status, headers, body = read_http(connection, path, address)
        if status != 200:
            raise RuntimeError('La ruta HTTPS no devolvio 200: ' + path)
        result = {'path': path, 'http': status}
        if path == '/health':
            if json.loads(body).get('status') != 'ok':
                raise RuntimeError('La web no informo salud correcta por HTTPS.')
        elif path == '/api/products':
            products = json.loads(body)
            if not isinstance(products, list) or not products:
                raise RuntimeError('El catalogo HTTPS no devolvio productos.')
            result['product_count'] = len(products)
        routes.append(result)
    status, headers, body = read_http(http.client.HTTPConnection(private_address, plain_port, timeout=6), '/health', address)
    location = next((value for key, value in headers.items() if key.lower() == 'location'), '')
    redirect = urllib.parse.urlsplit(location)
    if status not in (301, 302, 307, 308) or redirect.scheme != 'https' or redirect.hostname != address or redirect.port not in (None, 443) or redirect.path != '/health':
        raise RuntimeError('HTTP no redirige al HTTPS del servidor esperado.')
    return {'checked_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'public_ip': address,
            **certificate_info(cert), 'https_routes': routes,
            'http_redirect_status': status, 'http_redirect_location': location,
            'certificate_validation': 'Cadena confiada explicitamente con el certificado exportado y SAN IP verificado; sin desactivar la validacion TLS.',
            'scope': 'TLS hasta Traefik con certificado autofirmado de laboratorio. El trafico interno de aplicacion sigue usando HTTP.'}


def check_with_wait(address, private_address, cert, seconds=240):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            return check_endpoints(address, private_address, cert)
        except (OSError, ValueError, RuntimeError, http.client.HTTPException):
            time.sleep(3)
    raise RuntimeError('HTTPS o la redireccion no llegaron al estado esperado; no se anuncio el acceso publico.')


def wait_for_tls_crd(seconds=180):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        crd = get('crd', 'tlsstores.traefik.io')
        if crd and any(item.get('type') == 'Established' and item.get('status') == 'True'
                       for item in crd.get('status', {}).get('conditions', [])):
            return
        time.sleep(3)
    raise RuntimeError('La CRD TLSStore de Traefik aun no esta preparada; no se modifico el certificado.')


def ensure_openssl():
    if shutil.which('openssl'):
        return
    if not shutil.which('dnf'):
        raise RuntimeError('Falta OpenSSL y este servidor no ofrece dnf para instalarlo.')
    result = subprocess.run(['dnf', 'install', '-y', 'openssl'], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=180)
    if result.returncode or not shutil.which('openssl'):
        raise RuntimeError('No se pudo instalar OpenSSL desde los repositorios del servidor.')


def install(payload):
    documents = configuration(payload['files'])
    wait_for_tls_crd()
    existing_secret = ensure_platform_ownership(documents)
    ensure_openssl()
    cert, key = ensure_certificate(payload['public_ip'], existing_secret)
    secret = {'apiVersion': 'v1', 'kind': 'Secret',
              'metadata': {'name': SECRET, 'namespace': NAMESPACE, 'labels': LABELS},
              'type': 'kubernetes.io/tls',
              'data': {'tls.crt': base64.b64encode(cert.read_bytes()).decode(),
                       'tls.key': base64.b64encode(key.read_bytes()).decode()}}
    kube(['apply', '-f', '-'], document={'apiVersion': 'v1', 'kind': 'List', 'items': [secret, documents[1], documents[0]]})
    return check_with_wait(payload['public_ip'], payload['private_ip'], cert)


def main():
    os.umask(0o077)
    payload = json.load(sys.stdin)
    identity = json.loads(Path('/var/lib/tienda-cloud/k3s-owner.json').read_text())
    if os.geteuid() != 0 or identity != {'version': payload['k3s_version'], 'role': 'server'}:
        raise RuntimeError('Se requiere el servidor K3s propio.')
    address = public_ip(payload['public_ip'])
    ipaddress.IPv4Address(payload['private_ip'])
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'operation.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Otro proceso esta preparando HTTPS.') from None
        action = payload['action']
        if action == 'install':
            result = install(payload)
        elif action == 'check':
            result = check_with_wait(address, payload['private_ip'], STATE / 'server.crt', seconds=60)
        elif action == 'certificate':
            openssl(['x509', '-in', str(STATE / 'server.crt'), '-noout', '-checkip', address, '-checkend', '86400'])
            info = certificate_info(STATE / 'server.crt')
            print(json.dumps({'certificate_pem': (STATE / 'server.crt').read_text(), 'public_ip': address, **info}), flush=True)
            return
        else:
            raise ValueError('Accion TLS no prevista.')
        private_write(STATE / 'summary.json', (json.dumps(result, indent=2) + '\n').encode())
        print(json.dumps(result, indent=2), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error TLS: ' + str(error), file=sys.stderr)
        sys.exit(1)
