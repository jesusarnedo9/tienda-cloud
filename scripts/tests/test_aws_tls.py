"""HTTPS de laboratorio: criptografia real en loopback y limites sin AWS."""
import base64
import copy
import http.server
import json
import os
from pathlib import Path
import ssl
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from remote import aws_tls_node as node

ROOT = Path(__file__).resolve().parents[2]


def bundle():
    return {name: (ROOT / name).read_text() for name in node.PUBLIC_FILES}


def secret(cert, key):
    return {'metadata': {'labels': node.LABELS}, 'type': 'kubernetes.io/tls',
            'data': {'tls.crt': base64.b64encode(cert.read_bytes()).decode(),
                     'tls.key': base64.b64encode(key.read_bytes()).decode()}}


class PolicyTests(unittest.TestCase):
    def test_versioned_configuration_is_narrow_and_has_no_secret(self):
        documents = node.configuration(bundle())
        self.assertEqual([item['kind'] for item in documents], ['HelmChartConfig', 'TLSStore'])
        self.assertTrue(all(item['metadata']['namespace'] == 'kube-system' for item in documents))

    def test_other_files_destinations_and_modified_arguments_are_rejected(self):
        for change in ('file', 'namespace', 'arguments', 'secret'):
            files = bundle()
            if change == 'file': files['extra'] = '{}'
            else:
                index = 1 if change == 'secret' else 0
                doc = json.loads(files[node.PUBLIC_FILES[index]])
                if change == 'namespace': doc['metadata']['namespace'] = 'default'
                elif change == 'arguments': doc['spec']['valuesContent'] = '{}'
                else: doc['spec']['defaultCertificate']['secretName'] = 'foreign'
                files[node.PUBLIC_FILES[index]] = json.dumps(doc)
            with self.subTest(change=change), self.assertRaises(ValueError):
                node.configuration(files)

    def test_private_or_network_addresses_are_rejected(self):
        for address in ('127.0.0.1', '10.0.0.2', '0.0.0.0/0', '::1', '224.0.0.1'):
            with self.subTest(address=address), self.assertRaises(ValueError): node.public_ip(address)

    def test_foreign_default_store_is_not_replaced(self):
        foreign = {'metadata': {'name': 'default', 'namespace': 'other'}}
        with mock.patch.object(node, 'kube', return_value=json.dumps({'items': [foreign]})), \
             self.assertRaisesRegex(RuntimeError, 'ajeno'):
            node.ensure_platform_ownership(node.configuration(bundle()))

    def test_foreign_helm_configuration_is_not_replaced(self):
        with mock.patch.object(node, 'kube', return_value='{"items": []}'), \
             mock.patch.object(node, 'get', return_value={'metadata': {'labels': {}}}), \
             self.assertRaisesRegex(RuntimeError, 'distinta'):
            node.ensure_platform_ownership(node.configuration(bundle()))

    def test_missing_crd_stops_before_platform_changes(self):
        with mock.patch.object(node, 'get', return_value=None), \
             mock.patch.object(node.time, 'monotonic', side_effect=[0, 0, 4]), \
             mock.patch.object(node.time, 'sleep'), self.assertRaisesRegex(RuntimeError, 'CRD'):
            node.wait_for_tls_crd(seconds=3)

    def test_missing_openssl_is_installed_from_the_operating_system(self):
        import subprocess
        with mock.patch.object(node.shutil, 'which', side_effect=[None, '/usr/bin/dnf', '/usr/bin/openssl']), \
             mock.patch.object(node.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            node.ensure_openssl()
        self.assertEqual(run.call_args.args[0], ['dnf', 'install', '-y', 'openssl'])

    def test_failed_openssl_installation_stops_without_exposing_package_output(self):
        import subprocess
        with mock.patch.object(node.shutil, 'which', side_effect=[None, '/usr/bin/dnf']), \
             mock.patch.object(node.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, b'', b'private-output')), \
             self.assertRaisesRegex(RuntimeError, 'instalar OpenSSL'):
            node.ensure_openssl()

    def test_kubernetes_error_does_not_print_the_private_payload(self):
        import subprocess
        failure = subprocess.CompletedProcess([], 1, b'', b'private material should not be emitted')
        with mock.patch.object(node.subprocess, 'run', return_value=failure), self.assertRaises(RuntimeError) as raised:
            node.kube(['apply', '-f', '-'], {'private': 'never print me'})
        self.assertNotIn('private material', str(raised.exception))
        self.assertNotIn('never print me', str(raised.exception))


class CertificateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.object(node, 'STATE', Path(self.temp.name))
        patcher.start(); self.addCleanup(patcher.stop)

    def test_certificate_has_the_ip_san_and_private_key_permissions(self):
        cert, key = node.ensure_certificate('8.8.8.8', None)
        self.assertEqual(os.stat(key).st_mode & 0o777, 0o600)
        self.assertEqual(node.openssl(['x509', '-in', str(cert), '-noout', '-checkip', '8.8.8.8']).returncode, 0)
        self.assertNotEqual(node.openssl(['x509', '-in', str(cert), '-noout', '-checkip', '1.1.1.1'], check=False).returncode, 0)
        self.assertEqual(len(node.certificate_info(cert)['certificate_sha256']), 64)

    def test_second_install_preserves_the_existing_identity(self):
        cert, key = node.ensure_certificate('8.8.8.8', None)
        original = (cert.read_bytes(), key.read_bytes())
        node.ensure_certificate('8.8.8.8', secret(cert, key))
        self.assertEqual((cert.read_bytes(), key.read_bytes()), original)

    def test_changed_public_ip_renews_only_the_owned_identity(self):
        cert, key = node.ensure_certificate('8.8.8.8', None)
        previous = secret(cert, key); before = cert.read_bytes()
        node.ensure_certificate('1.1.1.1', previous)
        self.assertNotEqual(cert.read_bytes(), before)
        self.assertEqual(node.openssl(['x509', '-in', str(cert), '-noout', '-checkip', '1.1.1.1']).returncode, 0)

    def test_mismatched_secret_and_lost_private_file_are_rejected(self):
        cert, key = node.ensure_certificate('8.8.8.8', None)
        previous = secret(cert, key); before = key.read_bytes()
        changed = copy.deepcopy(previous); changed['data']['tls.key'] = 'changed'
        with self.assertRaisesRegex(RuntimeError, 'difiere'):
            node.ensure_certificate('8.8.8.8', changed)
        self.assertEqual(key.read_bytes(), before)
        key.unlink()
        with self.assertRaisesRegex(RuntimeError, 'incompleto'):
            node.ensure_certificate('8.8.8.8', previous)

    def test_secret_without_local_private_files_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'sin sus archivos'):
            node.ensure_certificate('8.8.8.8', {'metadata': {'labels': node.LABELS}})

    def test_export_rejects_extra_pem_material(self):
        cert, key = node.ensure_certificate('8.8.8.8', None)
        cert.write_bytes(cert.read_bytes() + key.read_bytes())
        with self.assertRaisesRegex(ValueError, 'unico certificado'):
            node.certificate_info(cert)


class ExportTests(unittest.TestCase):
    def test_export_accepts_only_the_public_certificate_and_preserves_private_key_on_server(self):
        import aws_tls
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.object(node, 'STATE', root / 'server'):
                cert, key = node.ensure_certificate('8.8.8.8', None)
            (root / 'infra').mkdir()
            (root / 'infra/tools.lock.json').write_text('{"k3s":{"version":"test"}}')
            (root / 'scripts/remote').mkdir(parents=True)
            (root / 'scripts/remote/aws_tls_node.py').write_text('pass')
            connection = {'nodes': [{'public_ip': '8.8.8.8', 'private_ip': '10.0.0.1'}],
                          'key': root / 'key', 'hosts': root / 'hosts', 'state': root / 'output'}
            response = json.dumps({'certificate_pem': cert.read_text(), 'public_ip': '8.8.8.8', **node.certificate_info(cert)})
            with mock.patch.object(aws_tls, 'ROOT', root), \
                 mock.patch.object(aws_tls, 'connection_context', return_value=connection), \
                 mock.patch.object(aws_tls, 'remote_call', return_value=response), \
                 mock.patch.object(aws_tls.sys, 'argv', ['aws_tls.py', '--action', 'certificate']), \
                 mock.patch('builtins.print') as output:
                aws_tls.main()
            self.assertEqual((root / 'output/tienda-cloud.crt').read_bytes(), cert.read_bytes())
            self.assertEqual([item.name for item in (root / 'output').iterdir()], ['tienda-cloud.crt'])
            self.assertNotIn('PRIVATE KEY', repr(output.call_args_list))

    def test_export_does_not_accept_a_private_key_appended_to_a_certificate(self):
        import aws_tls
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.object(node, 'STATE', root / 'server'):
                cert, key = node.ensure_certificate('8.8.8.8', None)
            (root / 'infra').mkdir()
            (root / 'infra/tools.lock.json').write_text('{"k3s":{"version":"test"}}')
            (root / 'scripts/remote').mkdir(parents=True)
            (root / 'scripts/remote/aws_tls_node.py').write_text('pass')
            connection = {'nodes': [{'public_ip': '8.8.8.8', 'private_ip': '10.0.0.1'}],
                          'key': root / 'key', 'hosts': root / 'hosts', 'state': root / 'output'}
            response = json.dumps({'certificate_pem': cert.read_text() + key.read_text(),
                                   'public_ip': '8.8.8.8', **node.certificate_info(cert)})
            with mock.patch.object(aws_tls, 'ROOT', root), \
                 mock.patch.object(aws_tls, 'connection_context', return_value=connection), \
                 mock.patch.object(aws_tls, 'remote_call', return_value=response), \
                 mock.patch.object(aws_tls.sys, 'argv', ['aws_tls.py', '--action', 'certificate']), \
                 mock.patch('builtins.print'), self.assertRaisesRegex(ValueError, 'certificado publico valido'):
                aws_tls.main()
            self.assertFalse((root / 'output/tienda-cloud.crt').exists())


class TLSLoopbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.object(node, 'STATE', Path(self.temp.name)); patcher.start(); self.addCleanup(patcher.stop)
        self.cert, self.key = node.ensure_certificate('8.8.8.8', None)
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                if self.path == '/health': body = b'{"status":"ok"}'
                elif self.path == '/api/products': body = b'[{"id":1}]'
                else: body = b'<html>Tienda Cloud test</html>'
                self.send_response(200); self.end_headers(); self.wfile.write(body)
        class Redirect(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                self.send_response(308); self.send_header('Location', self.server.destination + self.path); self.end_headers()
        self.https = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(self.cert), str(self.key))
        self.https.socket = context.wrap_socket(self.https.socket, server_side=True)
        self.http = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Redirect)
        self.http.destination = 'https://8.8.8.8'
        for server in (self.https, self.http):
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            self.addCleanup(server.server_close); self.addCleanup(server.shutdown)

    def check(self, address='8.8.8.8', cert=None):
        return node.check_endpoints(address, '127.0.0.1', cert or self.cert,
                                    secure_port=self.https.server_port, plain_port=self.http.server_port)

    def test_real_tls_verifies_the_exported_certificate_and_ip(self):
        report = self.check()
        self.assertEqual([item['http'] for item in report['https_routes']], [200, 200, 200])
        self.assertEqual(report['http_redirect_status'], 308)
        self.assertEqual(report['https_routes'][2]['product_count'], 1)

    def test_wrong_ip_is_rejected_by_the_tls_handshake(self):
        with self.assertRaises(ssl.SSLCertVerificationError): self.check(address='1.1.1.1')

    def test_untrusted_certificate_is_rejected(self):
        other = Path(self.temp.name) / 'other'
        with mock.patch.object(node, 'STATE', other):
            cert, key = node.ensure_certificate('8.8.8.8', None)
        with self.assertRaises(ssl.SSLCertVerificationError): self.check(cert=cert)

    def test_redirect_to_another_host_is_rejected(self):
        self.http.destination = 'https://example.invalid'
        with self.assertRaisesRegex(RuntimeError, 'redirige'): self.check()


if __name__ == '__main__':
    unittest.main()
