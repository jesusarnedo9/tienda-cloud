"""Pruebas del despliegue: limites del paquete, secretos y pedido real por HTTP local."""
import copy
import http.server
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import aws_deploy
from remote import aws_deploy_node as deploy

ROOT = SCRIPTS.parent
# El contenedor monta solamente scripts; la fixture replica el contrato publico de release.
RELEASE = {'source_commit': 'a' * 40, 'images': {}}
for name in ('catalog', 'orders', 'web', 'postgres'):
    repository = 'docker.io/library/postgres' if name == 'postgres' else 'ghcr.io/jesusarnedo9/tienda-cloud-' + name
    RELEASE['images'][name] = {'platform': 'linux/amd64', 'reference': repository + '@sha256:' + 'b' * 64}


def secret_document():
    import base64
    return {'apiVersion': 'v1', 'kind': 'List', 'items': [
        {'apiVersion': 'v1', 'kind': 'Secret',
         'metadata': {'name': name, 'namespace': 'tienda-cloud', 'labels': {'app.kubernetes.io/part-of': 'tienda-cloud'}},
         'data': {key: base64.b64encode(b'x' * 43).decode()}} for name, key in deploy.SECRET_KEYS.items()]}


class BundleTests(unittest.TestCase):
    def test_requires_digest_origin_platform_and_exact_image_set(self):
        self.assertEqual(sum(deploy.validate_release(RELEASE).values()), 5)
        for mutation in ('tag', 'registry', 'platform', 'missing'):
            value = copy.deepcopy(RELEASE)
            if mutation == 'tag':
                value['images']['web']['reference'] = 'ghcr.io/jesusarnedo9/tienda-cloud-web:latest'
            elif mutation == 'registry':
                value['images']['web']['reference'] = 'example.invalid/web@sha256:' + 'b' * 64
            elif mutation == 'platform':
                value['images']['web']['platform'] = 'linux/arm64'
            else:
                del value['images']['web']
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                deploy.validate_release(value)

    def test_rejects_extra_private_files_or_path_traversal_before_writing(self):
        for extra in ('.env', '../../.ssh/key.pem', 'output/aws/terraform.tfstate'):
            files = dict.fromkeys(deploy.PUBLIC_FILES, 'public')
            files[extra] = 'must not be sent'
            with self.subTest(extra=extra), mock.patch.object(deploy, 'private_write') as write, self.assertRaises(ValueError):
                deploy.prepare_bundle(files, RELEASE)
            write.assert_not_called()

    def test_public_bundle_never_reads_an_env_or_key(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in deploy.PUBLIC_FILES:
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text('public')
            (root / '.env').write_text('private')
            (root / 'secret.pem').write_text('private key')
            bundle = aws_deploy.public_bundle(root)
            self.assertEqual(set(bundle), set(deploy.PUBLIC_FILES))
            self.assertNotIn('private', json.dumps(bundle))

    def test_rejects_rendered_image_substitution(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(deploy, 'STATE', Path(directory)), \
             mock.patch.object(deploy, 'kube', return_value='kind: Deployment\n  image: example.invalid/unverified:latest\n'):
            with self.assertRaisesRegex(ValueError, 'no coinciden'):
                deploy.prepare_bundle(dict.fromkeys(deploy.PUBLIC_FILES, 'public'), RELEASE)


class SecretTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patch = mock.patch.object(deploy, 'STATE', Path(self.temp.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.file = deploy.STATE / 'credentials.json'

    def test_generates_credentials_once_and_reuses_them(self):
        with mock.patch.object(deploy, 'get_object', return_value=None), mock.patch.object(deploy, 'kube') as kube:
            deploy.ensure_secrets()
            first = self.file.read_bytes()
            deploy.ensure_secrets()
            self.assertEqual(self.file.read_bytes(), first)
            self.assertEqual(len(deploy.validate_secrets(json.loads(first))), 3)
            self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
            self.assertTrue(all(call.kwargs.get('private') for call in kube.call_args_list))

    def test_existing_credentials_without_local_file_are_not_regenerated(self):
        with mock.patch.object(deploy, 'get_object', return_value={'data': {'private': 'value'}}), \
             mock.patch.object(deploy, 'kube') as kube, self.assertRaisesRegex(RuntimeError, 'No se regeneraron'):
            deploy.ensure_secrets()
        self.assertFalse(self.file.exists())
        kube.assert_not_called()

    def test_existing_volume_without_local_file_is_preserved(self):
        def get(kind, name):
            return {'metadata': {'name': name}} if kind == 'pvc' else None
        with mock.patch.object(deploy, 'get_object', side_effect=get), mock.patch.object(deploy, 'kube') as kube, \
             self.assertRaises(RuntimeError):
            deploy.ensure_secrets()
        kube.assert_not_called()

    def test_different_live_credentials_are_not_overwritten(self):
        self.file.write_text(json.dumps(secret_document()))
        old = secret_document()['items'][0]
        old['data']['POSTGRES_PASSWORD'] = 'different'
        with mock.patch.object(deploy, 'get_object', return_value=old), mock.patch.object(deploy, 'kube') as kube, \
             self.assertRaisesRegex(RuntimeError, 'No se reemplazaron'):
            deploy.ensure_secrets()
        kube.assert_not_called()

    def test_private_apply_errors_never_echo_secret_patch(self):
        with mock.patch.object(deploy.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, b'', b'confidential password')) as run:
            with self.assertRaises(RuntimeError) as error:
                deploy.kube(['apply', '-f', '/private/credentials.json'], private=True)
        self.assertNotIn('confidential', str(error.exception))
        self.assertEqual(run.call_args.kwargs['stderr'], subprocess.PIPE)
        self.assertEqual(run.call_args.kwargs['stdout'], subprocess.PIPE)

    def test_secret_namespace_and_fields_are_checked(self):
        for mutation in ('namespace', 'name', 'short', 'extra'):
            document = secret_document()
            first = document['items'][0]
            if mutation == 'namespace':
                first['metadata']['namespace'] = 'kube-system'
            elif mutation == 'name':
                first['metadata']['name'] = 'unrelated'
            elif mutation == 'short':
                first['data']['POSTGRES_PASSWORD'] = 'eA=='
            else:
                first['data']['another-field'] = 'eA=='
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                deploy.validate_secrets(document)

    def test_unowned_or_running_migration_is_not_deleted(self):
        for job in ({'metadata': {'labels': {}}},
                    {'metadata': {'labels': {'app.kubernetes.io/part-of': 'tienda-cloud'}}, 'status': {'active': 1}}):
            def get(kind, name):
                return job if kind == 'job' else None
            with self.subTest(job=job), mock.patch.object(deploy, 'get_object', side_effect=get), \
                 mock.patch.object(deploy, 'ensure_secrets'), mock.patch.object(deploy, 'kube') as kube, self.assertRaises(RuntimeError):
                deploy.deploy(Path('/public/overlay'))
            self.assertFalse(any(call.args[0][0] == 'delete' for call in kube.call_args_list))


class ApiEndpointTests(unittest.TestCase):
    def test_ready_nodes_do_not_allow_a_public_internal_api_endpoint(self):
        version = 'v1.36.6+k3s1'
        payload = {'action': 'deploy', 'k3s': {'version': version},
                   'nodes': [{'name': 'server', 'private_ip': '10.80.10.10'}]}
        nodes = {'items': [{'metadata': {'name': 'server'}, 'status': {
            'nodeInfo': {'kubeletVersion': version}, 'conditions': [{'type': 'Ready', 'status': 'True'}]}}]}
        owner = mock.Mock()
        owner.read_text.return_value = json.dumps({'version': version, 'role': 'server'})
        for address in ('198.51.100.10', '10.80.10.10'):
            endpoints = {'items': [{'endpoints': [{'addresses': [address]}]}]}
            def query(arguments, **kwargs):
                return json.dumps(nodes if arguments[1] == 'nodes' else endpoints)
            with self.subTest(address=address), mock.patch.object(deploy, 'Path', return_value=owner), \
                 mock.patch.object(deploy.os, 'geteuid', return_value=0), mock.patch.object(deploy, 'kube', side_effect=query):
                if address != '10.80.10.10':
                    with self.assertRaisesRegex(RuntimeError, 'IP privada'):
                        deploy.validate_cluster(payload)
                else:
                    self.assertEqual(deploy.validate_cluster(payload), nodes['items'])


class DiagnosticTests(unittest.TestCase):
    def test_storage_diagnostic_only_reads_and_survives_unavailable_logs(self):
        def query(arguments, **kwargs):
            if arguments[0] == 'logs':
                raise RuntimeError('El pod todavia no esta ejecutandose.')
            return 'public status'
        with mock.patch.object(deploy, 'kube', side_effect=query) as kube, mock.patch('builtins.print'):
            deploy.storage_diagnostics()
        self.assertEqual(kube.call_count, 8)
        self.assertTrue(all(call.args[0][0] in ('get', 'logs') for call in kube.call_args_list))
        self.assertTrue(all(call.kwargs['capture'] for call in kube.call_args_list))

    def test_diagnostic_driver_does_not_try_to_read_a_deploy_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'deploy/releases').mkdir(parents=True)
            (root / 'deploy/releases/450f9e5.json').write_text(json.dumps(RELEASE))
            (root / 'infra').mkdir()
            (root / 'infra/tools.lock.json').write_text(json.dumps({'k3s': {'version': 'v1.36.6+k3s1'}}))
            (root / 'scripts/remote').mkdir(parents=True)
            (root / 'scripts/remote/aws_deploy_node.py').write_text('# public code')
            connection = {'nodes': [{'name': 'server'}], 'key': Path('/private/key'), 'hosts': Path('/private/hosts'), 'state': root}
            with mock.patch.object(aws_deploy, 'ROOT', root), mock.patch.object(aws_deploy, 'connection_context', return_value=connection), \
                 mock.patch.object(aws_deploy, 'remote_call') as remote, mock.patch.object(aws_deploy.sys, 'argv', ['aws_deploy.py', '--action', 'diagnose']):
                aws_deploy.main()
            self.assertEqual(remote.call_count, 1)
            self.assertEqual(remote.call_args.args[4]['action'], 'diagnose')


class SmokeHttpTests(unittest.TestCase):
    def exercise(self, broken=None):
        state = {'stock': 3, 'new_orders': 0, 'requests': {}, 'post_count': 0}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, status, value):
                data = value if isinstance(value, bytes) else json.dumps(value).encode()
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                product = {'id': 1, 'price': '12.30', 'stock': state['stock']}
                if self.path == '/':
                    self.answer(200, b'<!doctype html><html lang="es"></html>')
                elif self.path == '/health':
                    self.answer(200, {'status': 'ok'})
                elif self.path.startswith('/api/products?'):
                    self.answer(200, [product])
                elif self.path == '/api/products/1':
                    self.answer(200, product)
                else:
                    self.answer(200, {'id': 'order-1', 'total': '12.30'})

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                key = self.headers['Idempotency-Key']
                state['post_count'] += 1
                if broken == 'always_502' or (broken == 'initial_502' and state['post_count'] == 1):
                    self.answer(502, {'detail': 'not ready'})
                    return
                if key in state['requests']:
                    if broken == 'double_stock':
                        state['stock'] -= 1
                    self.answer(200, {'id': 'order-2' if broken == 'new_id' else 'order-1', 'total': '12.30'})
                else:
                    state['requests'][key] = True
                    state['stock'] -= 1
                    state['new_orders'] += 1
                    self.answer(503 if broken == 'committed_503' else 201, {'id': 'order-1', 'total': '12.30'})

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            summary = deploy.check_store('http://127.0.0.1:' + str(server.server_port))
            return state, summary
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_real_http_checks_one_order_same_key_and_single_stock_change(self):
        state, summary = self.exercise()
        self.assertEqual(state['new_orders'], 1)
        self.assertEqual(state['post_count'], 2)
        self.assertEqual(state['stock'], 2)
        self.assertEqual(summary['stock_after'], summary['stock_before'] - 1)

    def test_recovers_transient_502_with_the_same_idempotency_key(self):
        with mock.patch.object(deploy.time, 'sleep'):
            state, summary = self.exercise('initial_502')
        self.assertEqual(state['new_orders'], 1)
        self.assertEqual(len(state['requests']), 1)
        self.assertEqual(state['post_count'], 3)
        self.assertEqual(summary['stock_after'], 2)
        self.assertTrue(summary['creation_retried'])

    def test_recovers_committed_order_after_lost_success_response(self):
        with mock.patch.object(deploy.time, 'sleep'):
            state, summary = self.exercise('committed_503')
        self.assertEqual(state['new_orders'], 1)
        self.assertEqual(summary['creation_status'], 200)
        self.assertTrue(summary['creation_retried'])
        self.assertIn('order_recovered_200', summary['checks'])
        self.assertNotIn('order_201', summary['checks'])
        self.assertEqual(summary['stock_after'], 2)

    def test_persistent_502_fails_at_the_deadline(self):
        with mock.patch.object(deploy.time, 'monotonic', side_effect=[0, 0, 100]), mock.patch.object(deploy.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, 'tiempo esperado: HTTP 502'):
                self.exercise('always_502')

    def test_write_retry_requires_an_idempotency_key(self):
        with mock.patch.object(deploy, 'http_json') as request, self.assertRaises(ValueError):
            deploy.ready_http('http://127.0.0.1', '/api/orders', 90, 'POST', {})
        request.assert_not_called()

    def test_detects_new_order_on_replay(self):
        with self.assertRaisesRegex(RuntimeError, 'mismo pedido'):
            self.exercise('new_id')

    def test_detects_a_second_stock_deduction(self):
        with self.assertRaisesRegex(RuntimeError, 'exactamente una vez'):
            self.exercise('double_stock')


if __name__ == '__main__':
    unittest.main()
