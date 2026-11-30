#!/usr/bin/env python3
"""Instalacion y sincronizacion acotada de Argo CD en nuestro servidor K3s."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

STATE = Path('/var/lib/tienda-cloud/argocd')
KUBECTL = ['/usr/local/bin/k3s', 'kubectl', '--kubeconfig', '/etc/rancher/k3s/k3s.yaml']
REPOSITORY = 'https://github.com/jesusarnedo9/tienda-cloud.git'
PUBLIC_FILES = ('deploy/gitops/project.json', 'deploy/gitops/application.json', 'deploy/gitops/permissions.json')


def kube(arguments, namespace='argocd', document=None):
    command = KUBECTL + (['--namespace', namespace] if namespace else []) + list(arguments)
    result = subprocess.run(command, input=json.dumps(document).encode() if document is not None else None,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=360)
    if result.returncode:
        # Un error de Secret puede contener sus datos. No se vuelca la respuesta cruda.
        raise RuntimeError('kubectl fallo en Argo CD al ejecutar ' + arguments[0] + ' (codigo ' + str(result.returncode) + ').')
    return result.stdout.decode()


def get_object(kind, name, namespace='argocd'):
    text = kube(['get', kind, name, '--ignore-not-found', '-o', 'json'], namespace=namespace)
    return json.loads(text) if text.strip() else None


def apply(document):
    return kube(['apply', '--server-side', '--field-manager=tienda-cloud-argocd', '-f', '-'], namespace=None, document=document)


def private_write(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(file.parent), delete=False) as stream:
        stream.write(data)
        temporary = stream.name
    os.chmod(temporary, 0o600)
    os.replace(temporary, str(file))


def validate_spec(spec):
    if spec.get('version') != 'v3.6.3' or not re.fullmatch(r'[a-f0-9]{40}', spec.get('source_commit', '')):
        raise ValueError('La version de Argo CD no corresponde al hito revisado.')
    names = {'namespace-install.yaml', 'application-crd.yaml', 'appproject-crd.yaml', 'applicationset-crd.yaml'}
    if set(spec.get('files', {})) != names:
        raise ValueError('El instalador requiere exactamente los cuatro manifiestos oficiales revisados.')
    for name, item in spec['files'].items():
        prefix = 'https://raw.githubusercontent.com/argoproj/argo-cd/' + spec['source_commit'] + '/manifests/'
        expected = prefix + ('crds/' if name.endswith('-crd.yaml') else '') + name
        if item.get('url') != expected or not re.fullmatch(r'[a-f0-9]{64}', item.get('sha256', '')):
            raise ValueError('Origen o checksum no previsto para un manifiesto de Argo CD.')
    origins = {'quay.io/argoproj/argocd:v3.6.3', 'ghcr.io/dexidp/dex:v2.46.0',
               'public.ecr.aws/docker/library/redis:8.10.1-alpine'}
    if set(spec.get('images', {})) != origins:
        raise ValueError('La lista de imagenes de la plataforma no corresponde a la version revisada.')
    for source, target in spec['images'].items():
        if not re.fullmatch(re.escape(source.rsplit(':', 1)[0]) + r'@sha256:[a-f0-9]{64}', target):
            raise ValueError('Imagen de plataforma sin origen o digest valido.')


def download(item, destination):
    if destination.exists() and hashlib.sha256(destination.read_bytes()).hexdigest() == item['sha256']:
        return
    with urllib.request.urlopen(item['url'], timeout=60) as response:
        data = response.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != item['sha256']:
        raise RuntimeError('No coincide el SHA256 del manifiesto oficial. No se aplico ese archivo.')
    private_write(destination, data)


def json_documents(text):
    # kubectl create -o json imprime objetos consecutivos para un YAML multidocumento.
    decoder = json.JSONDecoder()
    items = []
    while text.strip():
        text = text.lstrip()
        value, end = decoder.raw_decode(text)
        items.extend(value['items'] if value.get('kind') == 'List' else [value])
        text = text[end:]
    return {'apiVersion': 'v1', 'kind': 'List', 'items': items}


def configure_platform(document, spec):
    if document.get('kind') != 'List' or not document.get('items'):
        raise ValueError('El manifiesto oficial no produjo una lista valida.')
    allowed = {'ServiceAccount', 'Role', 'RoleBinding', 'ConfigMap', 'Secret', 'Service',
               'Deployment', 'StatefulSet', 'NetworkPolicy'}
    image_count = 0
    inclusions = [{'apiGroups': ['', 'apps', 'networking.k8s.io'],
                   'kinds': ['ConfigMap', 'Service', 'Deployment', 'ReplicaSet', 'Pod', 'Ingress'],
                   'clusters': ['https://kubernetes.default.svc']}]
    for item in document['items']:
        kind = item['kind']
        if kind not in allowed:
            raise ValueError('La instalacion intento agregar un tipo de recurso no revisado.')
        metadata = item['metadata']
        metadata['namespace'] = 'argocd'
        if kind == 'Service' and item.get('spec', {}).get('type', 'ClusterIP') != 'ClusterIP':
            raise ValueError('El panel debe permanecer como servicio interno.')
        if kind == 'ConfigMap' and metadata['name'] == 'argocd-cm':
            item.setdefault('data', {}).update({'application.resourceTrackingMethod': 'annotation',
                'resource.respectRBAC': 'normal', 'resource.inclusions': json.dumps(inclusions),
                'timeout.reconciliation': '60s', 'timeout.reconciliation.jitter': '15s'})
        if kind == 'ConfigMap' and metadata['name'] == 'argocd-cmd-params-cm':
            item.setdefault('data', {}).update({'controller.status.processors': '5',
                'controller.operation.processors': '2', 'reposerver.parallelism.limit': '2'})
        if kind in ('Deployment', 'StatefulSet'):
            pod = item['spec']['template']['spec']
            for container in pod.get('containers', []) + pod.get('initContainers', []):
                old = container.get('image')
                if old not in spec['images']:
                    raise ValueError('El manifiesto incluyo una imagen de plataforma no revisada.')
                container['image'] = spec['images'][old]
                image_count += 1
                memory = '512Mi' if metadata['name'] in ('argocd-application-controller', 'argocd-repo-server') else '256Mi'
                container.setdefault('resources', {}).update({'requests': {'cpu': '25m', 'memory': '64Mi'},
                    'limits': {'cpu': '1', 'memory': memory}})
    if image_count < 7:
        raise ValueError('Faltan componentes esperados en la instalacion de Argo CD.')
    return document


def cluster_registration():
    # El proceso usa su ServiceAccount del cluster: no se exporta un bearer token.
    return {'apiVersion': 'v1', 'kind': 'Secret', 'type': 'Opaque',
        'metadata': {'name': 'tienda-cloud-in-cluster', 'namespace': 'argocd',
                     'labels': {'argocd.argoproj.io/secret-type': 'cluster'}},
        'stringData': {'name': 'tienda-cloud-local', 'server': 'https://kubernetes.default.svc',
                      'namespaces': 'tienda-cloud', 'clusterResources': 'false',
                      'config': json.dumps({'tlsClientConfig': {'insecure': False}})}}


def validate_bundle(files):
    if set(files) != set(PUBLIC_FILES):
        raise ValueError('El paquete GitOps no contiene la lista publica esperada.')
    documents = {name: json.loads(value) for name, value in files.items()}
    project = documents[PUBLIC_FILES[0]]
    app = documents[PUBLIC_FILES[1]]
    if project['kind'] != 'AppProject' or app['kind'] != 'Application':
        raise ValueError('Proyecto o Application no validos.')
    if project['spec']['sourceRepos'] != [REPOSITORY] or project['spec']['destinations'] != [
            {'namespace': 'tienda-cloud', 'server': 'https://kubernetes.default.svc'}]:
        raise ValueError('El proyecto GitOps apunta a un origen o destino ajeno.')
    if app.get('metadata', {}).get('finalizers') or app['spec']['source'] != {
            'repoURL': REPOSITORY, 'targetRevision': 'main', 'path': 'deploy/kubernetes/gitops'}:
        raise ValueError('Application con origen no previsto o eliminacion en cascada.')
    if 'automated' in app['spec'].get('syncPolicy', {}) or app.get('operation'):
        raise ValueError('Este primer hito requiere sincronizacion manual.')
    if project['metadata'] != {'name': 'tienda-cloud', 'namespace': 'argocd'} or app['metadata'] != project['metadata']:
        raise ValueError('Los objetos de control deben permanecer en argocd.')
    allowed = {('', 'ConfigMap'), ('', 'Service'), ('apps', 'Deployment'), ('networking.k8s.io', 'Ingress')}
    kinds = {(item['group'], item['kind']) for item in project['spec'].get('namespaceResourceWhitelist', [])}
    if kinds != allowed or project['spec'].get('clusterResourceWhitelist') != [] or project['spec'].get('clusterResourceBlacklist') != [{'group': '*', 'kind': '*'}]:
        raise ValueError('El proyecto permite recursos fuera de las aplicaciones.')
    if app['spec'].get('project') != 'tienda-cloud' or app['spec'].get('destination') != project['spec']['destinations'][0]:
        raise ValueError('La Application apunta a un destino ajeno.')
    permissions = documents[PUBLIC_FILES[2]]
    accounts = {'argocd-application-controller', 'argocd-server'}
    expected = {(kind, 'tienda-cloud-' + account) for kind in ('Role', 'RoleBinding') for account in accounts}
    observed = set()
    for item in permissions.get('items', []):
        metadata = item.get('metadata', {})
        identity = (item.get('kind'), metadata.get('name'))
        if identity not in expected or identity in observed or metadata.get('namespace') != 'tienda-cloud':
            raise ValueError('Los permisos GitOps deben estar acotados a tienda-cloud.')
        observed.add(identity)
        account = metadata['name'][len('tienda-cloud-'):]
        if item['kind'] == 'RoleBinding':
            if item.get('roleRef') != {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': metadata['name']} or item.get('subjects') != [{'kind': 'ServiceAccount', 'name': account, 'namespace': 'argocd'}]:
                raise ValueError('El binding no corresponde a la cuenta y rol previstos.')
        else:
            writable = {('', 'services'), ('', 'configmaps'), ('apps', 'deployments'), ('networking.k8s.io', 'ingresses')}
            readable = writable | {('apps', 'replicasets'), ('', 'pods'), ('', 'pods/log'), ('', 'events')}
            for rule in item.get('rules', []):
                for group in rule['apiGroups']:
                    for resource in rule['resources']:
                        pair = (group, resource)
                        verbs = {'get', 'list', 'watch'}
                        if account == 'argocd-application-controller' and pair in writable:
                            verbs |= {'create', 'update', 'patch', 'delete'}
                        if pair not in readable or not set(rule['verbs']) <= verbs:
                            raise ValueError('El rol intenta acceder a datos o permisos ajenos.')
    if permissions.get('kind') != 'List' or observed != expected:
        raise ValueError('Faltan los cuatro objetos de permisos previstos.')
    return documents


def install(spec, files, register_application=True):
    validate_spec(spec)
    documents = validate_bundle(files)
    expected = {'version': spec['version'], 'source_commit': spec['source_commit']}
    owner_file = STATE / 'owner.json'
    namespace = get_object('namespace', 'argocd')
    if owner_file.exists():
        if json.loads(owner_file.read_text()) != expected:
            raise RuntimeError('Hay otra version instalada. No se actualizo Argo CD implicitamente.')
    elif namespace or any(get_object('crd', name + '.argoproj.io') for name in ('applications', 'appprojects', 'applicationsets')):
        raise RuntimeError('Ya existe una instalacion de Argo CD ajena al ayudante.')
    private_write(owner_file, json.dumps(expected).encode())
    apply({'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': 'argocd',
           'labels': {'app.kubernetes.io/part-of': 'tienda-cloud-platform'}}})
    directory = STATE / 'source' / spec['source_commit']
    for name, item in spec['files'].items():
        download(item, directory / name)
    print('[1/3] Definiciones de Argo CD verificadas por SHA256...', flush=True)
    for name in ('application-crd.yaml', 'appproject-crd.yaml', 'applicationset-crd.yaml'):
        kube(['apply', '--server-side', '--field-manager=tienda-cloud-argocd', '-f', str(directory / name)])
    for name in ('applications', 'appprojects', 'applicationsets'):
        kube(['wait', '--for=condition=Established', 'crd/' + name + '.argoproj.io', '--timeout=90s'])
    rendered = json_documents(kube(['create', '--dry-run=client', '--validate=false',
                                '-f', str(directory / 'namespace-install.yaml'), '-o', 'json']))
    platform = configure_platform(rendered, spec)
    # Las contrasenas y claves que genero Argo CD se conservan en las reejecuciones.
    platform['items'] = [item for item in platform['items'] if item['kind'] != 'Secret' or not get_object('secret', item['metadata']['name'])]
    print('[2/3] Plataforma con permisos por namespace y servicios internos...', flush=True)
    apply(platform)
    apply(documents[PUBLIC_FILES[2]])
    apply(cluster_registration())
    for kind, name in [('statefulset', 'argocd-application-controller'),
                       ('deployment', 'argocd-repo-server'), ('deployment', 'argocd-server'),
                       ('deployment', 'argocd-redis')]:
        kube(['rollout', 'status', kind + '/' + name, '--timeout=300s'])
    print('[3/3] Proyecto acotado; sincronizacion manual y sin poda...', flush=True)
    apply(documents[PUBLIC_FILES[0]])
    if register_application:
        existing = get_object('application', 'tienda-cloud')
        if existing and existing['spec'].get('project') != 'tienda-cloud':
            raise RuntimeError('Ya existe una Application del mismo nombre en otro proyecto.')
        if not existing:
            apply(documents[PUBLIC_FILES[1]])
    print('Argo CD preparado. La aplicacion requiere una sincronizacion explicita.', flush=True)


def summary():
    app = get_object('application', 'tienda-cloud')
    if not app:
        return {'application_exists': False}
    status = app.get('status', {})
    return {'checked_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'application_exists': True, 'application': app['metadata']['name'],
        'sync': status.get('sync', {}).get('status', 'Unknown'),
        'health': status.get('health', {}).get('status', 'Unknown'),
        'revision': status.get('sync', {}).get('revision'),
        'operation_phase': status.get('operationState', {}).get('phase'),
        'conditions': [item['type'] for item in status.get('conditions', [])]}


def ensure_application_scope(app):
    expected_source = {'repoURL': REPOSITORY, 'targetRevision': 'main', 'path': 'deploy/kubernetes/gitops'}
    expected_destination = {'server': 'https://kubernetes.default.svc', 'namespace': 'tienda-cloud'}
    spec = app.get('spec', {}) if app else {}
    if spec.get('project') != 'tienda-cloud' or spec.get('source') != expected_source or spec.get('destination') != expected_destination:
        raise RuntimeError('La Application no conserva el origen y destino revisados.')
    if 'automated' in spec.get('syncPolicy', {}) or app.get('metadata', {}).get('finalizers'):
        raise RuntimeError('La Application cambio la politica manual de este hito.')


def synchronize(revision):
    if not re.fullmatch(r'[a-f0-9]{40}', revision or ''):
        raise ValueError('La sincronizacion requiere un commit completo verificado.')
    app = get_object('application', 'tienda-cloud')
    ensure_application_scope(app)
    if app.get('operation'):
        raise RuntimeError('Ya hay una sincronizacion solicitada; espera antes de repetirla.')
    request_id = uuid.uuid4().hex
    operation = {'initiatedBy': {'username': 'tienda-cloud-helper'},
        'info': [{'name': 'tienda-cloud-request', 'value': request_id}],
        'sync': {'revision': revision, 'prune': False}}
    kube(['patch', 'application', 'tienda-cloud', '--type=merge', '-p', json.dumps({'operation': operation})])
    deadline = time.monotonic() + 480
    while time.monotonic() < deadline:
        app = get_object('application', 'tienda-cloud')
        state = app.get('status', {}).get('operationState', {})
        info = state.get('operation', {}).get('info', [])
        current = any(item.get('name') == 'tienda-cloud-request' and item.get('value') == request_id for item in info)
        if current and state.get('phase') in ('Failed', 'Error'):
            raise RuntimeError('Argo CD informo una sincronizacion fallida. Consulta el estado y sus eventos.')
        status = app.get('status', {})
        if current and state.get('phase') == 'Succeeded' and status.get('sync', {}).get('status') == 'Synced' and \
                status.get('sync', {}).get('revision') == revision and status.get('health', {}).get('status') == 'Healthy':
            result = summary()
            private_write(STATE / 'sync-summary.json', (json.dumps(result, indent=2) + '\n').encode())
            return result
        time.sleep(3)
    raise RuntimeError('La sincronizacion no alcanzo Synced y Healthy dentro del plazo.')


def access_details():
    secret = get_object('secret', 'argocd-initial-admin-secret')
    if not secret or 'password' not in secret.get('data', {}):
        raise RuntimeError('La clave inicial ya no esta disponible. Usa las credenciales que administras.')
    password = base64.b64decode(secret['data']['password'], validate=True).decode()
    if not password or len(password) > 1024:
        raise ValueError('Credencial inicial no valida.')
    return {'username': 'admin', 'password': password, 'local_url': 'https://localhost:8090'}


def main():
    os.umask(0o077)
    payload = json.load(sys.stdin)
    if os.geteuid() != 0 or json.loads(Path('/var/lib/tienda-cloud/k3s-owner.json').read_text()) != {
            'version': payload['k3s_version'], 'role': 'server'}:
        raise RuntimeError('Este ayudante requiere el servidor K3s propio.')
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'operation.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Otro proceso esta operando Argo CD.') from None
        action = payload['action']
        if action == 'install':
            if not get_object('statefulset', 'db', namespace='tienda-cloud'):
                raise RuntimeError('Primero prepara la tienda y sus datos con aws_session.py.')
            install(payload['argocd'], payload['files'])
        elif action == 'sync':
            synchronize(payload.get('revision'))
        elif action == 'access':
            print(json.dumps(access_details()), flush=True)
            return
        elif action != 'status':
            raise ValueError('Accion GitOps no prevista.')
        print(json.dumps(summary(), indent=2), flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error GitOps: ' + str(error), file=sys.stderr)
        sys.exit(1)
