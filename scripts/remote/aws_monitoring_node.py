#!/usr/bin/env python3
"""Instala el monitoreo del laboratorio con chart y herramientas verificados."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request

STATE = Path('/var/lib/tienda-cloud/monitoring')
KUBECONFIG = '/etc/rancher/k3s/k3s.yaml'
KUBE = ['/usr/local/bin/k3s', 'kubectl', '--kubeconfig', KUBECONFIG]
PUBLIC_FILES = ('deploy/monitoring/values.json', 'deploy/monitoring/dashboard.json')


def private_write(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(file.parent), delete=False) as stream:
        stream.write(data)
        temporary = stream.name
    os.chmod(temporary, 0o600)
    os.replace(temporary, str(file))


def kube(arguments, document=None):
    result = subprocess.run(KUBE + ['-n', 'monitoring'] + list(arguments),
        input=json.dumps(document).encode() if document is not None else None,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=360)
    if result.returncode:
        raise RuntimeError('kubectl fallo en monitoreo al ejecutar ' + arguments[0] + '.')
    return result.stdout.decode()


def apply(document):
    kube(['apply', '--server-side', '--field-manager=tienda-cloud-monitoring', '-f', '-'], document)


def get_object(kind, name):
    text = kube(['get', kind, name, '--ignore-not-found', '-o', 'json'])
    return json.loads(text) if text.strip() else None


def download(item, destination):
    if destination.exists() and hashlib.sha256(destination.read_bytes()).hexdigest() == item['sha256']:
        return
    with urllib.request.urlopen(item['url'], timeout=60) as response:
        data = response.read(100 * 1024 * 1024 + 1)
    if len(data) > 100 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != item['sha256']:
        raise RuntimeError('SHA256 de la descarga de monitoreo no valido.')
    private_write(destination, data)


def validate_configuration(helm, spec, files):
    if helm.get('version') != 'v4.3.2' or spec.get('chart_version') != '94.2.2':
        raise ValueError('Version de Helm o chart fuera del hito revisado.')
    expected = 'https://github.com/prometheus-community/helm-charts/releases/download/kube-prometheus-stack-94.2.2/kube-prometheus-stack-94.2.2.tgz'
    if spec.get('chart_url') != expected or not re.fullmatch(r'[a-f0-9]{64}', spec.get('chart_sha256', '')):
        raise ValueError('Origen o checksum del chart no valido.')
    package = helm['packages']['linux_amd64']
    if package['url'] != 'https://get.helm.sh/helm-v4.3.2-linux-amd64.tar.gz' or not re.fullmatch(r'[a-f0-9]{64}', package.get('sha256', '')):
        raise ValueError('Paquete Helm no valido.')
    if set(files) != set(PUBLIC_FILES):
        raise ValueError('El paquete debe contener solo valores y dashboard publicos.')
    values, dashboard = (json.loads(files[name]) for name in PUBLIC_FILES)
    if values['grafana']['admin'] != {'existingSecret': 'monitoring-grafana-admin', 'userKey': 'admin-user', 'passwordKey': 'admin-password'}:
        raise ValueError('Grafana debe usar el Secret generado fuera de los valores.')
    if values['grafana'].get('adminPassword') or values['grafana']['ingress']['enabled'] or values['grafana']['service']['type'] != 'ClusterIP':
        raise ValueError('Grafana debe usar credenciales externas al chart y un servicio interno.')
    if values['prometheus']['ingress']['enabled'] or values['prometheus']['service']['type'] != 'ClusterIP':
        raise ValueError('Prometheus debe permanecer como servicio interno.')
    if values['grafana'].get('env', {}).get('GF_PLUGINS_PREINSTALL_DISABLED') != 'true':
        raise ValueError('El dashboard inicial usa plugins incluidos en la imagen; no preinstala versiones flotantes.')
    if values['prometheus-node-exporter']['hostNetwork'] or values['alertmanager']['enabled']:
        raise ValueError('Configuracion ajena al alcance inicial del laboratorio.')
    if values['prometheus']['serviceAccount']['createTokenSecret'] or not values['prometheus']['controlPlaneScrapeClass']['enabled']:
        raise ValueError('Se requiere el token proyectado del pod para las metricas del cluster.')
    if dashboard.get('uid') != 'tienda-cloud' or len(dashboard.get('panels', [])) != 6:
        raise ValueError('El dashboard no corresponde a la primera version revisada.')
    images = spec.get('images', [])
    if len(images) != 7 or not all(re.fullmatch(r'(docker.io|quay.io|registry.k8s.io)/[^@]+@sha256:[a-f0-9]{64}', image) for image in images):
        raise ValueError('Las siete imagenes de monitoreo deben estar fijadas por digest.')
    by_repository = {image.split('@')[0]: image.split('@')[1] for image in images}
    bindings = [
        ('docker.io/grafana/grafana', values['grafana']['image'], 'sha', True),
        ('quay.io/kiwigrid/k8s-sidecar', values['grafana']['sidecar']['image'], 'sha', True),
        ('quay.io/prometheus-operator/prometheus-operator', values['prometheusOperator']['image'], 'sha', True),
        ('quay.io/prometheus-operator/prometheus-config-reloader', values['prometheusOperator']['prometheusConfigReloader']['image'], 'sha', True),
        ('quay.io/prometheus/prometheus', values['prometheus']['prometheusSpec']['image'], 'sha', True),
        ('quay.io/prometheus/node-exporter', values['prometheus-node-exporter']['image'], 'digest', False),
        ('registry.k8s.io/kube-state-metrics/kube-state-metrics', values['kube-state-metrics']['image'], 'sha', False)]
    if set(by_repository) != {item[0] for item in bindings}:
        raise ValueError('Repositorios de imagenes ajenos a la version revisada.')
    for repository, image_values, field, bare in bindings:
        digest = by_repository[repository]
        expected_value = digest.split(':', 1)[1] if bare else digest
        if image_values != {field: expected_value}:
            raise ValueError('Los valores de imagen no coinciden con el lock revisado.')
    return values, dashboard


def ensure_helm(spec):
    package = spec['packages']['linux_amd64']
    archive = STATE / 'helm.tar.gz'
    download(package, archive)
    with tarfile.open(archive, mode='r:gz') as source:
        payload = source.extractfile('linux-amd64/helm').read()
    binary = STATE / 'helm'
    private_write(binary, payload)
    os.chmod(str(binary), 0o755)
    return binary


def ensure_credentials():
    file = STATE / 'credentials.json'
    existing = get_object('secret', 'monitoring-grafana-admin')
    if file.exists():
        credentials = json.loads(file.read_text())
    elif existing:
        raise RuntimeError('Ya hay credenciales pero falta el archivo propio. No se reemplazaron.')
    else:
        credentials = {'username': 'admin', 'password': secrets.token_urlsafe(32)}
        private_write(file, (json.dumps(credentials) + '\n').encode())
    if credentials.get('username') != 'admin' or len(credentials.get('password', '')) < 32:
        raise ValueError('Credenciales propias no validas.')
    data = {'admin-user': base64.b64encode(credentials['username'].encode()).decode(),
            'admin-password': base64.b64encode(credentials['password'].encode()).decode()}
    if existing and existing.get('data') != data:
        raise RuntimeError('El Secret no coincide con las credenciales propias. No se reemplazo.')
    apply({'apiVersion': 'v1', 'kind': 'Secret', 'type': 'Opaque',
           'metadata': {'name': 'monitoring-grafana-admin', 'namespace': 'monitoring'}, 'data': data})


def install(helm, spec, files):
    values, dashboard = validate_configuration(helm, spec, files)
    owner = STATE / 'owner.json'
    expected = {'helm': helm['version'], 'chart': spec['chart_version']}
    if owner.exists():
        if json.loads(owner.read_text()) != expected:
            raise RuntimeError('Otra version de monitoreo esta instalada; no se actualizo implicitamente.')
    elif get_object('namespace', 'monitoring'):
        raise RuntimeError('El namespace de monitoreo ya existe y no pertenece al ayudante.')
    private_write(owner, json.dumps(expected).encode())
    apply({'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': 'monitoring',
           'labels': {'app.kubernetes.io/part-of': 'tienda-cloud-monitoring'}}})
    ensure_credentials()
    print('[1/3] Helm y chart con SHA256 verificados...', flush=True)
    binary = ensure_helm(helm)
    chart = STATE / 'kube-prometheus-stack.tgz'
    download({'url': spec['chart_url'], 'sha256': spec['chart_sha256']}, chart)
    values_file = STATE / 'values.json'
    private_write(values_file, json.dumps(values).encode())
    apply({'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'tienda-cloud-dashboard',
           'namespace': 'monitoring', 'labels': {'grafana_dashboard': '1'}},
           'data': {'tienda-cloud.json': json.dumps(dashboard)}})
    print('[2/3] Prometheus, Grafana y exportadores internos...', flush=True)
    command = [str(binary), '--kubeconfig', KUBECONFIG, '--namespace', 'monitoring', 'upgrade', '--install',
               'monitoring', str(chart), '--values', str(values_file), '--wait', '--timeout', '8m', '--history-max', '2']
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    private_write(STATE / 'helm-last.log', result.stdout + result.stderr)
    if result.returncode:
        raise RuntimeError('Helm no termino correctamente. Consulta --action diagnose; el detalle quedo en el archivo privado helm-last.log.')
    kube(['wait', '--for=create', 'statefulset/prometheus-monitoring-prometheus', '--timeout=180s'])
    kube(['rollout', 'status', 'statefulset/prometheus-monitoring-prometheus', '--timeout=240s'])
    print('[3/3] Verificando que se reciban metricas reales...', flush=True)


def http_json(port, path, headers=None):
    request = urllib.request.Request('http://127.0.0.1:' + str(port) + path, headers=headers or {})
    with urllib.request.urlopen(request, timeout=8) as response:
        return json.load(response)


def query(expression):
    response = http_json(18900, '/api/v1/query?' + urllib.parse.urlencode({'query': expression}))
    if response.get('status') != 'success':
        raise RuntimeError('Prometheus no devolvio una consulta correcta.')
    return response['data']['result']


def scalar(expression):
    result = query(expression)
    return float(result[0]['value'][1]) if result else 0


def check_metrics():
    nodes = len(json.loads(kube(['get', 'nodes', '-o', 'json']))['items'])
    desired = json.loads(kube(['get', 'deployment', 'web', '-n', 'tienda-cloud', '-o', 'json']))['spec']['replicas']
    credentials = json.loads((STATE / 'credentials.json').read_text())
    authorization = 'Basic ' + base64.b64encode((credentials['username'] + ':' + credentials['password']).encode()).decode()
    forwards = [subprocess.Popen(KUBE + ['-n', 'monitoring', 'port-forward', '--address', '127.0.0.1',
                'svc/' + name, mapping], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for name, mapping in [('monitoring-prometheus', '18900:9090'), ('monitoring-grafana', '18901:80')]]
    deadline = time.monotonic() + 240
    try:
        while time.monotonic() < deadline:
            try:
                node_count = scalar('count(node_uname_info)')
                ready = scalar('sum(kube_deployment_status_replicas_available{namespace="tienda-cloud",deployment="web"})')
                containers = scalar('count(container_memory_working_set_bytes{namespace="tienda-cloud",container!="",container!="POD"})')
                health = http_json(18901, '/api/health')
                dashboard = http_json(18901, '/api/dashboards/uid/tienda-cloud', {'Authorization': authorization})
                datasource = http_json(18901, '/api/datasources/uid/prometheus/health', {'Authorization': authorization})
                if node_count >= nodes and ready == desired and containers > 0 and health.get('database') == 'ok' and dashboard.get('dashboard', {}).get('uid') == 'tienda-cloud' and datasource.get('status') == 'OK':
                    report = {'checked_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                        'nodes_with_metrics': int(node_count), 'web_desired_replicas': desired,
                        'web_available_replicas_in_prometheus': int(ready), 'container_memory_series': int(containers),
                        'grafana_database': 'ok', 'grafana_datasource_health': 'OK', 'dashboard_uid': 'tienda-cloud',
                        'scope': 'Metricas de nodos, contenedores y replicas; no mide aun pedidos ni latencia de negocio.'}
                    private_write(STATE / 'summary.json', (json.dumps(report, indent=2) + '\n').encode())
                    return report
            except (ValueError, KeyError, RuntimeError, OSError):
                pass
            time.sleep(5)
        raise RuntimeError('No llegaron todas las metricas o el dashboard dentro del plazo. Consulta --action diagnose.')
    finally:
        for process in forwards:
            process.terminate()
            process.wait(timeout=10)


def diagnostics():
    for arguments in [['get', 'pods,services,statefulsets,deployments,daemonsets', '-o', 'wide'],
                      ['get', 'events', '--sort-by=.lastTimestamp']]:
        try:
            print(kube(arguments), flush=True)
        except RuntimeError as error:
            print(str(error), flush=True)


def main():
    os.umask(0o077)
    payload = json.load(sys.stdin)
    if os.geteuid() != 0 or json.loads(Path('/var/lib/tienda-cloud/k3s-owner.json').read_text()) != {
            'version': payload['k3s_version'], 'role': 'server'}:
        raise RuntimeError('Se requiere el servidor K3s propio.')
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'operation.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Otro proceso esta operando el monitoreo.') from None
        action = payload['action']
        if action == 'install':
            install(payload['helm'], payload['monitoring'], payload['files'])
            print(json.dumps(check_metrics(), indent=2), flush=True)
        elif action == 'check':
            print(json.dumps(check_metrics(), indent=2), flush=True)
        elif action == 'access':
            credentials = json.loads((STATE / 'credentials.json').read_text())
            credentials['local_url'] = 'http://localhost:8091/d/tienda-cloud'
            print(json.dumps(credentials), flush=True)
        elif action in ('status', 'diagnose'):
            diagnostics()
        else:
            raise ValueError('Accion de monitoreo no prevista.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error monitoreo: ' + str(error), file=sys.stderr)
        sys.exit(1)
