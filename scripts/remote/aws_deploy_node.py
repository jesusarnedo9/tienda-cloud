#!/usr/bin/env python3
"""Despliegue sobre nuestro servidor K3s; recibe solo archivos publicos por stdin."""
import base64
from collections import Counter
from decimal import Decimal
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

STATE = Path('/var/lib/tienda-cloud/app')
BINARY = '/usr/local/bin/k3s'
KUBECONFIG = '/etc/rancher/k3s/k3s.yaml'
NAMESPACE = 'tienda-cloud'
PUBLIC_FILES = (
    'deploy/kubernetes/base/kustomization.yaml', 'deploy/kubernetes/base/namespace.yaml',
    'deploy/kubernetes/base/postgres.yaml', 'deploy/kubernetes/base/migration.yaml',
    'deploy/kubernetes/base/catalog.yaml', 'deploy/kubernetes/base/orders.yaml',
    'deploy/kubernetes/base/web.yaml', 'deploy/kubernetes/base/nginx.conf',
    'deploy/kubernetes/local/kustomization.yaml', 'deploy/kubernetes/aws-lab/kustomization.yaml',
    'deploy/kubernetes/aws-lab/ingress.yaml', 'db/init/kustomization.yaml',
    'db/init/01-catalog.sh', 'db/migrations/kustomization.yaml',
    'db/migrations/migrate.sh', 'db/migrations/002-orders.sql',
)
SECRET_KEYS = {'db-admin': 'POSTGRES_PASSWORD', 'catalog-db': 'DB_PASSWORD', 'orders-db': 'DB_PASSWORD'}


def kube(arguments, capture=False, private=False):
    command = [BINARY, 'kubectl', '--kubeconfig', KUBECONFIG, '--namespace', NAMESPACE] + list(arguments)
    hidden = capture or private
    result = subprocess.run(command, stdout=subprocess.PIPE if hidden else None,
                            stderr=subprocess.PIPE if hidden else None, timeout=360)
    if result.returncode:
        # Los errores de apply de un Secret pueden incluir el contenido de un patch.
        raise RuntimeError('kubectl fallo al ejecutar ' + arguments[0] + ' (codigo ' + str(result.returncode) + ').')
    return result.stdout.decode() if capture else None


def get_object(kind, name):
    text = kube(['get', kind, name, '--ignore-not-found', '-o', 'json'], capture=True)
    return json.loads(text) if text.strip() else None


def private_write(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=str(file.parent), delete=False) as output:
        output.write(data)
        temporary = output.name
    os.chmod(temporary, 0o600)
    os.replace(temporary, str(file))


def validate_release(release):
    if not re.fullmatch(r'[a-f0-9]{40}', release.get('source_commit', '')):
        raise ValueError('La release no identifica el commit.')
    if set(release.get('images', {})) != {'catalog', 'orders', 'web', 'postgres'}:
        raise ValueError('La release debe identificar exactamente cuatro imagenes.')
    references = []
    for name, image in release['images'].items():
        repository = 'docker.io/library/postgres' if name == 'postgres' else 'ghcr.io/jesusarnedo9/tienda-cloud-' + name
        reference = image.get('reference', '')
        if image.get('platform') != 'linux/amd64' or not re.fullmatch(re.escape(repository) + r'@sha256:[a-f0-9]{64}', reference):
            raise ValueError('La imagen de ' + name + ' no tiene un origen, digest o plataforma valido.')
        references.extend([reference] * (2 if name == 'postgres' else 1))
    return Counter(references)


def prepare_bundle(files, release):
    expected = validate_release(release)
    if set(files) != set(PUBLIC_FILES):
        raise ValueError('El paquete debe contener solo la lista de archivos publicos permitidos.')
    if any(not isinstance(text, str) or len(text.encode()) > 1024 * 1024 for text in files.values()):
        raise ValueError('Contenido de archivo invalido o demasiado grande.')
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    bundle = STATE / 'bundles' / digest
    for relative, text in files.items():
        private_write(bundle / relative, text)
    overlay = bundle / 'deploy/kubernetes/aws-lab'
    rendered = kube(['kustomize', str(overlay)], capture=True)
    images = re.findall(r'(?m)^[ \t]+(?:-[ \t]+)?image:[ \t]+([^ \t\r\n]+)[ \t]*$', rendered)
    if Counter(images) != expected or re.search(r'(?m)^kind: Secret[ \t]*$', rendered):
        raise ValueError('Las imagenes renderizadas no coinciden con la release o incluyen credenciales versionadas.')
    return overlay


def validate_secrets(document):
    if document.get('apiVersion') != 'v1' or document.get('kind') != 'List':
        raise ValueError('Formato de credenciales locales inesperado.')
    items = document.get('items', [])
    names = [item.get('metadata', {}).get('name') for item in items]
    if len(items) != 3 or set(names) != set(SECRET_KEYS):
        raise ValueError('Se esperaban las tres credenciales de la tienda.')
    for item in items:
        metadata = item.get('metadata', {})
        name = metadata['name']
        if item.get('kind') != 'Secret' or metadata.get('namespace') != NAMESPACE:
            raise ValueError('Destino inesperado para las credenciales.')
        data = item.get('data', {})
        if set(data) != {SECRET_KEYS[name]}:
            raise ValueError('Campos inesperados en las credenciales.')
        try:
            password = base64.b64decode(data[SECRET_KEYS[name]], validate=True)
        except (ValueError, TypeError):
            raise ValueError('Codificacion de credenciales invalida.') from None
        if len(password) < 32:
            raise ValueError('Las credenciales locales no tienen la longitud prevista.')
    return items


def ensure_secrets():
    file = STATE / 'credentials.json'
    existing = {name: get_object('secret', name) for name in SECRET_KEYS}
    if not file.exists():
        if any(existing.values()) or get_object('pvc', 'data-db-0'):
            raise RuntimeError('Hay datos o credenciales previas pero falta el archivo local. No se regeneraron contrasenas.')
        items = []
        for name, key in SECRET_KEYS.items():
            password = secrets.token_urlsafe(32).encode()
            items.append({'apiVersion': 'v1', 'kind': 'Secret', 'type': 'Opaque',
                          'metadata': {'name': name, 'namespace': NAMESPACE,
                                       'labels': {'app.kubernetes.io/part-of': NAMESPACE}},
                          'data': {key: base64.b64encode(password).decode()}})
        private_write(file, json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': items}) + '\n')
    items = validate_secrets(json.loads(file.read_text()))
    for item in items:
        old = existing[item['metadata']['name']]
        if old and (old.get('data') != item['data'] or old['metadata'].get('labels', {}).get('app.kubernetes.io/part-of') != NAMESPACE):
            raise RuntimeError('Las credenciales existentes no corresponden al archivo propio. No se reemplazaron.')
    kube(['apply', '--server-side', '--field-manager=tienda-cloud-aws', '-f', str(file)], private=True)


def deploy(overlay):
    namespace = get_object('namespace', NAMESPACE)
    if namespace and namespace['metadata'].get('labels', {}).get('app.kubernetes.io/part-of') != NAMESPACE:
        raise RuntimeError('El namespace ya existe pero no esta identificado como Tienda Cloud.')
    kube(['apply', '-k', str(overlay), '-l', 'tienda-cloud/phase=bootstrap'])
    ensure_secrets()
    print('[1/4] PostgreSQL y su volumen persistente...', flush=True)
    kube(['apply', '-k', str(overlay), '-l', 'tienda-cloud/phase=database'])
    kube(['rollout', 'status', 'statefulset/db', '--timeout=300s'])
    job = get_object('job', 'migrate')
    if job:
        if job['metadata'].get('labels', {}).get('app.kubernetes.io/part-of') != NAMESPACE:
            raise RuntimeError('El Job migrate no pertenece al proyecto.')
        if job.get('status', {}).get('active', 0):
            raise RuntimeError('Ya hay una migracion en curso. Espera antes de repetir el despliegue.')
        kube(['delete', 'job', 'migrate', '--wait=true', '--timeout=30s'])
    print('[2/4] Migraciones versionadas...', flush=True)
    kube(['apply', '-k', str(overlay), '-l', 'tienda-cloud/phase=migration'])
    kube(['wait', '--for=condition=complete', 'job/migrate', '--timeout=180s'])
    print('[3/4] Catalogo, pedidos, web e Ingress...', flush=True)
    kube(['apply', '-k', str(overlay), '-l', 'tienda-cloud/phase=application'])
    for name in ('catalog', 'orders', 'web'):
        kube(['rollout', 'status', 'deployment/' + name, '--timeout=240s'])


def http_json(base, path, method='GET', body=None, key=None):
    headers = {'Accept': 'application/json'}
    data = None
    if body is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(body).encode()
    if key:
        headers['Idempotency-Key'] = key
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=15) as response:
        raw = response.read()
        return response.status, json.loads(raw) if raw else None


def ready_http(base, path, deadline, method='GET', body=None, key=None):
    if method != 'GET' and not key:
        raise ValueError('Los reintentos de escritura requieren una clave de idempotencia.')
    retried = False
    while True:
        try:
            status, value = http_json(base, path, method, body, key)
            return status, value, retried
        except urllib.error.HTTPError as error:
            if error.code not in (502, 503, 504):
                raise
            detail = 'HTTP ' + str(error.code)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            detail = 'conexion no disponible'
        if time.monotonic() >= deadline:
            raise RuntimeError('La ruta ' + path + ' no respondio dentro del tiempo esperado: ' + detail + '.')
        retried = True
        time.sleep(2)


def check_store(base):
    deadline = time.monotonic() + 90
    status, health, _ = ready_http(base, '/health', deadline)
    if status != 200 or health.get('status') != 'ok':
        raise RuntimeError('La web no devolvio el estado de salud esperado.')
    with urllib.request.urlopen(base + '/', timeout=15) as response:
        if response.status != 200 or b'<html' not in response.read().lower():
            raise RuntimeError('No se recibio la pagina principal de la tienda.')
    status, products, _ = ready_http(base, '/api/products?limit=100', deadline)
    available = [item for item in products if item['stock'] > 0]
    if status != 200 or not available:
        raise RuntimeError('No se pudieron consultar productos con stock.')
    product = max(available, key=lambda item: item['stock'])
    before = product['stock']
    key = str(uuid.uuid4())
    body = {'items': [{'product_id': product['id'], 'quantity': 1}]}
    creation_status, order, recovered = ready_http(base, '/api/orders', deadline, 'POST', body, key)
    if creation_status != 201 and not (creation_status == 200 and recovered):
        raise RuntimeError('El pedido nuevo no devolvio el codigo esperado.')
    if Decimal(order['total']) != Decimal(product['price']):
        raise RuntimeError('El pedido nuevo no devolvio el resultado esperado.')
    status, saved, _ = ready_http(base, '/api/orders/' + order['id'], deadline)
    if status != 200 or saved['id'] != order['id']:
        raise RuntimeError('El pedido no quedo disponible para consulta.')
    status, replay, _ = ready_http(base, '/api/orders', deadline, 'POST', body, key)
    if status != 200 or replay['id'] != order['id']:
        raise RuntimeError('El reintento no recupero el mismo pedido.')
    status, after, _ = ready_http(base, '/api/products/' + str(product['id']), deadline)
    if status != 200 or after['stock'] != before - 1:
        raise RuntimeError('El stock no se desconto exactamente una vez.')
    print('OK: web, catalogo, pedido HTTP ' + str(creation_status) + ', reintento 200 y stock descontado una vez.', flush=True)
    return {'order_id': order['id'], 'product_id': product['id'], 'stock_before': before, 'stock_after': after['stock'],
            'creation_status': creation_status, 'creation_retried': recovered,
            'checks': ['web_200', 'catalog', 'order_201' if creation_status == 201 else 'order_recovered_200', 'order_saved', 'retry_200_same_order', 'stock_once']}


def validate_cluster(payload):
    owner = json.loads(Path('/var/lib/tienda-cloud/k3s-owner.json').read_text())
    if os.geteuid() != 0 or owner != {'version': payload['k3s']['version'], 'role': 'server'}:
        raise RuntimeError('Este ayudante requiere el servidor creado por nuestro bootstrap.')
    nodes = json.loads(kube(['get', 'nodes', '-o', 'json'], capture=True))['items']
    expected = {node['name'] for node in payload['nodes']}
    if {node['metadata']['name'] for node in nodes} != expected:
        raise RuntimeError('El cluster no contiene exactamente los nodos del inventario propio.')
    for node in nodes:
        if node['status']['nodeInfo']['kubeletVersion'] != payload['k3s']['version'] or not any(
                condition['type'] == 'Ready' and condition['status'] == 'True' for condition in node['status']['conditions']):
            raise RuntimeError('Hay un nodo que no esta Ready o no corresponde a la version fijada.')
    if payload.get('action') in ('deploy', 'check'):
        document = json.loads(kube(['get', 'endpointslices', '-n', 'default',
            '-l', 'kubernetes.io/service-name=kubernetes', '-o', 'json'], capture=True))
        addresses = {address for item in document.get('items', [])
                     for endpoint in item.get('endpoints', []) for address in endpoint.get('addresses', [])}
        if addresses != {payload['nodes'][0]['private_ip']}:
            raise RuntimeError('La API interna no anuncia la IP privada del servidor. Ejecuta primero aws_k3s.py actualizado.')
    return nodes


def storage_diagnostics():
    queries = [
        ['get', 'endpointslices', '-n', 'default', '-l', 'kubernetes.io/service-name=kubernetes', '-o', 'wide'],
        ['get', 'storageclass', '-o', 'wide'],
        ['get', 'pods', '-n', 'kube-system', '-o', 'wide'],
        ['get', 'pvc', '-o', 'wide'],
        ['get', 'events', '--sort-by=.lastTimestamp'],
        ['get', 'events', '-n', 'kube-system', '--sort-by=.lastTimestamp'],
        ['logs', 'deployment/local-path-provisioner', '-n', 'kube-system', '--tail=50', '--pod-running-timeout=5s'],
        ['logs', 'deployment/local-path-provisioner', '-n', 'kube-system', '--previous', '--tail=50', '--pod-running-timeout=5s'],
    ]
    for query in queries:
        print('\nDiagnostico: ' + ' '.join(query), flush=True)
        try:
            text = kube(query, capture=True)
            print('\n'.join(text.splitlines()[-70:]), flush=True)
        except RuntimeError as error:
            print(str(error), flush=True)


def ensure_manual_deploy_allowed():
    crd = kube(['get', 'crd', 'applications.argoproj.io', '--ignore-not-found', '-o', 'name'], capture=True)
    if crd.strip():
        application = kube(['get', 'application', 'tienda-cloud', '-n', 'argocd',
                            '--ignore-not-found', '-o', 'name'], capture=True)
        if application.strip():
            raise RuntimeError('GitOps administra las aplicaciones. Usa aws_argocd.py para sincronizar; no se reaplicaron manifiestos manuales.')


def main():
    os.umask(0o077)
    payload = json.load(sys.stdin)
    nodes = validate_cluster(payload)
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'deploy.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Otro despliegue o chequeo de la tienda sigue en curso.') from None
        if payload['action'] == 'diagnose':
            storage_diagnostics()
            return
        if payload['action'] == 'status':
            kube(['get', 'pods,services,pvc,jobs,ingress', '-o', 'wide'])
            return
        if payload['action'] not in ('deploy', 'check'):
            raise ValueError('Accion invalida.')
        validate_release(payload['release'])
        if payload['action'] == 'deploy':
            ensure_manual_deploy_allowed()
            deploy(prepare_bundle(payload['files'], payload['release']))
        print('[4/4] Comprobando un pedido real por HTTP dentro del cluster...', flush=True)
        service = get_object('service', 'web')
        base = 'http://' + service['spec']['clusterIP'] + ':8080'
        smoke = check_store(base)
        pods = json.loads(kube(['get', 'pods', '-o', 'json'], capture=True))['items']
        summary = {'checked_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                   'release_commit': payload['release']['source_commit'], 'scope': 'HTTP desde el servidor EC2 hacia el Service web del cluster; no es una prueba de acceso desde Internet.',
                   'nodes': [{'name': node['metadata']['name'], 'version': node['status']['nodeInfo']['kubeletVersion']} for node in nodes],
                   'pods': [{'name': pod['metadata']['name'], 'node': pod['spec'].get('nodeName'),
                             'phase': pod['status']['phase'], 'images': [item['image'] for item in pod['spec']['containers']]} for pod in pods],
                   'smoke': smoke}
        private_write(STATE / 'deploy-summary.json', json.dumps(summary, indent=2) + '\n')
        kube(['get', 'pods,services,pvc,jobs,ingress', '-o', 'wide'])
        print('Tienda desplegada y comprobada dentro de AWS. El acceso publico se habilita por separado.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error de despliegue: ' + str(error), file=sys.stderr)
        sys.exit(1)
