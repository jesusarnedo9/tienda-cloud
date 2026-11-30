"""Controles del bootstrap sin AWS, SSH real ni modificaciones al sistema."""
import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


bootstrap = module('aws_k3s', SCRIPTS / 'aws_k3s.py')
node = module('aws_k3s_node', SCRIPTS / 'remote/aws_k3s_node.py')
BLOB = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + bytes(range(32))
PUBLIC = base64.b64encode(BLOB).decode()
FINGERPRINT = 'SHA256:' + base64.b64encode(hashlib.sha256(BLOB).digest()).decode().rstrip('=')
TOKEN = 'K10' + 'a' * 64 + '::agent:' + 'b' * 64


def fixture():
    inventory = {'region': 'us-east-1', 'server': {
        'instance_id': 'i-0123456789abcdef0', 'public_ip': '198.51.100.10',
        'private_ip': '10.80.10.10', 'user': 'ec2-user'}, 'workers': [{
        'instance_id': 'i-0123456789abcdef1', 'public_ip': '198.51.100.11',
        'private_ip': '10.80.10.11', 'user': 'ec2-user'}]}
    instances = []
    for item, role, name in ((inventory['server'], 'server', 'tienda-cloud-lab-server'),
                            (inventory['workers'][0], 'worker', 'tienda-cloud-lab-worker-1')):
        instances.append({'InstanceId': item['instance_id'], 'State': {'Name': 'running'},
                          'PublicIpAddress': item['public_ip'], 'PrivateIpAddress': item['private_ip'],
                          'Tags': [{'Key': k, 'Value': v} for k, v in {
                              'Project': 'tienda-cloud', 'ManagedBy': 'Terraform',
                              'Role': role, 'Name': name}.items()]})
    return inventory, {'Reservations': [{'Instances': instances}]}


class IdentityTests(unittest.TestCase):
    def test_console_plain_and_encoded(self):
        text = '<14>cloud-init: 256 ' + FINGERPRINT + ' root@server (ED25519)\n'
        self.assertEqual(bootstrap.console_fingerprint(text), FINGERPRINT)
        self.assertEqual(bootstrap.console_fingerprint(base64.b64encode(text.encode()).decode()), FINGERPRINT)

    def test_console_rejects_absent_or_ambiguous_identity(self):
        for value in ('', 'ECDSA key only', FINGERPRINT + ' root (ED25519)\nSHA256:' + 'z' * 43 + ' root (ED25519)'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                bootstrap.console_fingerprint(value)

    def test_keyscan_is_checked_against_aws(self):
        result = bootstrap.verified_keyscan('# comment\n198.51.100.10 ssh-ed25519 ' + PUBLIC, FINGERPRINT)
        self.assertEqual(result, 'ssh-ed25519 ' + PUBLIC)

    def test_pins_host_identity_with_the_lab_cli_without_latest(self):
        inventory, descriptions = fixture()
        server = bootstrap.validate_inventory(inventory, descriptions)[0]
        console = {'InstanceId': server['instance_id'],
                   'Output': '256 ' + FINGERPRINT + ' root@server (ED25519)\n'}
        commands = []

        def legacy_cli(command, **kwargs):
            commands.append(command)
            if command[0] == 'aws':
                if '--latest' in command:
                    return subprocess.CompletedProcess(command, 255, '', 'Unknown options: --latest')
                return subprocess.CompletedProcess(command, 0, json.dumps(console), '')
            if command[0] == 'ssh-keyscan':
                return subprocess.CompletedProcess(command, 0, server['public_ip'] + ' ssh-ed25519 ' + PUBLIC, '')
            raise AssertionError('No debe abrir una conexion SSH antes de verificar la identidad.')

        with mock.patch.object(bootstrap.subprocess, 'run', side_effect=legacy_cli):
            material, fingerprint = bootstrap.pinned_host_key('us-east-1', server)
        self.assertEqual(fingerprint, FINGERPRINT)
        self.assertEqual(material, 'ssh-ed25519 ' + PUBLIC)
        self.assertEqual(len(commands), 2)
        self.assertIn('get-console-output', commands[0])
        self.assertIn(server['instance_id'], commands[0])

    def test_rejects_substituted_host_key(self):
        with self.assertRaisesRegex(ValueError, 'no coincide'):
            bootstrap.verified_keyscan('host ssh-ed25519 ' + PUBLIC, 'SHA256:' + 'z' * 43)

    def test_rejects_malformed_ssh_wire_data(self):
        for value in ('!!!', base64.b64encode(b'bad').decode(), base64.b64encode(BLOB[:-1]).decode(),
                      base64.b64encode(BLOB + b'trailing').decode()):
            with self.subTest(value=value), self.assertRaises(ValueError):
                bootstrap.verified_keyscan('host ssh-ed25519 ' + value, FINGERPRINT)

    def test_short_and_malformed_join_tokens_are_rejected(self):
        self.assertEqual(bootstrap.secure_join_token(TOKEN), TOKEN)
        for value in ('password', 'K10abc::agent:token', TOKEN + '\n', ''):
            with self.subTest(value=value), self.assertRaises(ValueError):
                bootstrap.secure_join_token(value)

    def test_ssh_requires_pinned_key_and_never_disables_checks(self):
        inventory, descriptions = fixture()
        server = bootstrap.validate_inventory(inventory, descriptions)[0]
        command = bootstrap.ssh_command(server, Path('/private/key.pem'), Path('/private/known_hosts'), 'echo ready')
        self.assertIn('StrictHostKeyChecking=yes', command)
        self.assertIn('IdentitiesOnly=yes', command)
        self.assertIn('HostKeyAlias=tienda-cloud-' + server['instance_id'], command)
        self.assertNotIn('StrictHostKeyChecking=no', command)

    def test_join_token_travels_in_stdin_not_process_arguments(self):
        inventory, descriptions = fixture()
        worker = bootstrap.validate_inventory(inventory, descriptions)[1]
        with mock.patch.object(bootstrap.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            bootstrap.remote_call(worker, Path('/private/key'), Path('/private/hosts'), 'constant installer',
                                  {'join_token': TOKEN})
        args, kwargs = run.call_args
        self.assertNotIn(TOKEN, ' '.join(args[0]))
        self.assertEqual(json.loads(kwargs['input']), {'join_token': TOKEN})

    def test_aws_wrapper_rejects_mutating_operations(self):
        with mock.patch.object(bootstrap.subprocess, 'run') as run, self.assertRaises(ValueError):
            bootstrap.aws_read('us-east-1', 'ec2', 'terminate-instances', '--instance-ids', 'i-00000000')
        run.assert_not_called()

    def test_aws_error_does_not_echo_sensitive_error_body(self):
        result = subprocess.CompletedProcess([], 1, '', 'An error occurred (ExpiredToken): do not print this secret')
        with mock.patch.object(bootstrap.subprocess, 'run', return_value=result), self.assertRaises(RuntimeError) as error:
            bootstrap.aws_read('us-east-1', 'sts', 'get-caller-identity')
        self.assertIn('ExpiredToken', str(error.exception))
        self.assertNotIn('do not print this secret', str(error.exception))


    def test_diagnoses_unknown_latest_without_echoing_other_stderr(self):
        detail = bootstrap.aws_error_detail('Unknown options: --latest; confidential text', 255)
        self.assertIn('no reconoce --latest', detail)
        self.assertNotIn('confidential', detail)

    def test_unknown_error_requests_a_diagnostic_instead_of_claiming_permissions(self):
        detail = bootstrap.aws_error_detail('unknown internal failure with confidential body', 255)
        self.assertIn('codigo 255', detail)
        self.assertIn('sin --debug', detail)
        self.assertNotIn('confidential', detail)
        self.assertNotIn('permisos', detail)

    def test_safe_diagnostics_for_transport_and_credentials(self):
        examples = [('Unable to locate credentials: confidential', 'credenciales'),
                    ('Could not connect to the endpoint URL: confidential', 'endpoint'),
                    ('SSL validation failed: confidential', 'certificado HTTPS'),
                    ('Could not connect to proxy URL: confidential', 'proxy'),
                    ("'utf-8' codec can't decode byte 0xff: confidential", 'decodificar')]
        for stderr, expected in examples:
            with self.subTest(expected=expected):
                detail = bootstrap.aws_error_detail(stderr, 255)
                self.assertIn(expected, detail)
                self.assertNotIn('confidential', detail)


class InventoryTests(unittest.TestCase):
    def test_reads_roles_from_valid_owned_instances(self):
        nodes = bootstrap.validate_inventory(*fixture())
        self.assertEqual([n['role'] for n in nodes], ['server', 'agent'])

    def test_rejects_an_instance_from_another_project(self):
        inventory, descriptions = fixture()
        descriptions['Reservations'][0]['Instances'][0]['Tags'][0]['Value'] = 'another-project'
        with self.assertRaises(ValueError):
            bootstrap.validate_inventory(inventory, descriptions)

    def test_rejects_stale_ip_or_stopped_instance(self):
        for field, value in (('PublicIpAddress', '198.51.100.99'), ('State', {'Name': 'stopped'})):
            inventory, descriptions = fixture()
            descriptions['Reservations'][0]['Instances'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                bootstrap.validate_inventory(inventory, descriptions)

    def test_rejects_duplicate_inventory_instances(self):
        inventory, descriptions = fixture()
        inventory['workers'][0]['instance_id'] = inventory['server']['instance_id']
        with self.assertRaises(ValueError):
            bootstrap.validate_inventory(inventory, descriptions)

    def test_names_must_match_role(self):
        inventory, descriptions = fixture()
        descriptions['Reservations'][0]['Instances'][0]['Tags'][-1]['Value'] = 'tienda-cloud-lab-worker-9'
        with self.assertRaises(ValueError):
            bootstrap.validate_inventory(inventory, descriptions)


class RemoteConfigTests(unittest.TestCase):
    def setUp(self):
        inventory, descriptions = fixture()
        self.nodes = bootstrap.validate_inventory(inventory, descriptions)

    def test_server_enables_secret_encryption_and_private_admin_config(self):
        config = node.node_config({'role': 'server', 'node': self.nodes[0]})
        self.assertEqual(config['advertise-address'], self.nodes[0]['private_ip'])
        self.assertNotEqual(config['advertise-address'], self.nodes[0]['public_ip'])
        self.assertTrue(config['secrets-encryption'])
        self.assertEqual(config['write-kubeconfig-mode'], '0600')
        self.assertEqual(config['agent-token-file'], '/etc/rancher/k3s/agent-bootstrap-token')
        self.assertNotIn('token', config)

    def test_worker_joins_private_address_with_token_file(self):
        config = node.node_config({'role': 'agent', 'node': self.nodes[1],
                                   'server_private_ip': self.nodes[0]['private_ip'], 'join_token': TOKEN})
        self.assertEqual(config['server'], 'https://10.80.10.10:6443')
        self.assertEqual(config['token-file'], '/etc/rancher/k3s/join-token')
        self.assertNotIn(TOKEN, json.dumps(config))

    def test_corrupted_download_does_not_replace_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'download'
            destination.write_bytes(b'previous')
            with mock.patch.object(node.urllib.request, 'urlopen', return_value=io.BytesIO(b'changed')):
                with self.assertRaisesRegex(RuntimeError, 'SHA256'):
                    node.download_verified('https://example.invalid/file', hashlib.sha256(b'expected').hexdigest(), destination)
            self.assertEqual(destination.read_bytes(), b'previous')
            self.assertEqual(len(list(Path(directory).iterdir())), 1)

    def test_ready_wait_tolerates_initial_api_delay(self):
        ready = {'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]}}
        responses = [subprocess.CompletedProcess([], 1, b'', b'connection refused'),
                     subprocess.CompletedProcess([], 0, json.dumps(ready).encode(), b'')]
        with mock.patch.object(node.subprocess, 'run', side_effect=responses) as run, mock.patch.object(node.time, 'sleep'):
            node.wait_server_ready('server')
        self.assertEqual(run.call_count, 2)

    def test_waits_until_api_service_uses_the_private_address(self):
        def response(address):
            return subprocess.CompletedProcess([], 0, json.dumps({'items': [{'endpoints': [{'addresses': [address]}]}]}).encode())
        with mock.patch.object(node.subprocess, 'run', side_effect=[response('198.51.100.10'), response('10.80.10.10')]) as run, \
             mock.patch.object(node.time, 'sleep'), mock.patch('builtins.print'):
            node.wait_private_api_address('10.80.10.10')
        self.assertEqual(run.call_count, 2)
        self.assertIn('endpointslices', run.call_args.args[0])

    def test_public_api_address_cannot_pass_as_private_service_endpoint(self):
        public = json.dumps({'items': [{'endpoints': [{'addresses': ['198.51.100.10']}]}]}).encode()
        with mock.patch.object(node.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, public)), \
             mock.patch.object(node.time, 'monotonic', side_effect=[0, 0, 100]), mock.patch.object(node.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, 'IP privada esperada'):
                node.wait_private_api_address('10.80.10.10')

    def test_ready_wait_has_deadline(self):
        with mock.patch.object(node.time, 'monotonic', side_effect=[0, 241]):
            with self.assertRaisesRegex(RuntimeError, 'Ready'):
                node.wait_server_ready('server')


class RepeatabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for field, value in (('STATE', self.root / 'state'), ('CONFIG', self.root / 'etc/config.yaml'),
                             ('BINARY', self.root / 'bin/k3s')):
            patch = mock.patch.object(node, field, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.binary = b'pinned binary'
        inventory, descriptions = fixture()
        self.nodes = bootstrap.validate_inventory(inventory, descriptions)
        self.spec = {'version': 'v1.36.6+k3s1', 'binary_url': 'https://example.invalid/k3s',
                     'binary_sha256': hashlib.sha256(self.binary).hexdigest(),
                     'installer_url': 'https://example.invalid/install.sh', 'installer_sha256': '0' * 64}
        self.calls = []
        self.active = False

    def run_node(self, role, token=TOKEN):
        payload = {'role': role, 'node': self.nodes[0 if role == 'server' else 1], 'k3s': self.spec,
                   'server_private_ip': self.nodes[0]['private_ip'], 'join_token': token}

        def download(url, checksum, target):
            target.write_bytes(self.binary if target == node.BINARY else b'installer')

        def run(command, **kwargs):
            self.calls.append(command)
            if command[:2] == ['systemctl', 'is-active']:
                return subprocess.CompletedProcess(command, 0 if self.active else 3)
            if command[:2] == ['systemctl', 'restart']:
                self.active = True
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.object(node, 'validate_platform'), mock.patch.object(node, 'download_verified', side_effect=download), \
             mock.patch.object(node.subprocess, 'run', side_effect=run), mock.patch.object(node, 'wait_server_ready'), mock.patch.object(node, 'wait_private_api_address'), \
             mock.patch.object(node.os, 'umask'), mock.patch.object(node.sys, 'stdin', io.StringIO(json.dumps(payload))), \
             mock.patch('builtins.print'):
            node.main()

    def test_server_rerun_preserves_token_and_does_not_restart(self):
        self.run_node('server')
        token_path = node.CONFIG.parent / 'agent-bootstrap-token'
        token = token_path.read_text()
        self.assertEqual(len(token.strip()), 64)
        self.calls.clear()
        self.run_node('server')
        self.assertEqual(token_path.read_text(), token)
        self.assertFalse(any(command[:2] == ['systemctl', 'restart'] for command in self.calls))

    def test_agent_rerun_only_restarts_when_token_changes(self):
        self.run_node('agent')
        self.calls.clear()
        self.run_node('agent')
        self.assertFalse(any(command[:2] == ['systemctl', 'restart'] for command in self.calls))
        updated = TOKEN[:-1] + 'c'
        self.run_node('agent', updated)
        self.assertTrue(any(command[:2] == ['systemctl', 'restart'] for command in self.calls))
        self.assertEqual((node.CONFIG.parent / 'join-token').read_text().strip(), updated)

    def test_fixes_owned_server_api_address_without_changing_token_or_binary(self):
        self.run_node('server')
        config = json.loads(node.CONFIG.read_text())
        del config['advertise-address']
        node.CONFIG.write_text(json.dumps(config))
        token = (node.CONFIG.parent / 'agent-bootstrap-token').read_bytes()
        binary = node.BINARY.read_bytes()
        self.calls.clear()
        self.run_node('server')
        self.assertEqual(json.loads(node.CONFIG.read_text())['advertise-address'], self.nodes[0]['private_ip'])
        self.assertEqual((node.CONFIG.parent / 'agent-bootstrap-token').read_bytes(), token)
        self.assertEqual(node.BINARY.read_bytes(), binary)
        self.assertTrue(any(command[:2] == ['systemctl', 'restart'] for command in self.calls))
        self.assertTrue(any('deployment/local-path-provisioner' in command for command in self.calls))
        self.calls.clear()
        self.run_node('server')
        self.assertFalse(any(command[:2] == ['systemctl', 'restart'] for command in self.calls))
        self.assertFalse(any('deployment/local-path-provisioner' in command for command in self.calls))

    def test_does_not_overwrite_unowned_configuration(self):
        node.CONFIG.parent.mkdir(parents=True)
        node.CONFIG.write_text('{}')
        with self.assertRaisesRegex(RuntimeError, 'ajena'):
            self.run_node('server')
        self.assertEqual(node.CONFIG.read_text(), '{}')

    def test_does_not_upgrade_an_owned_node_implicitly(self):
        self.run_node('server')
        self.spec['version'] = 'v999.0.0+k3s1'
        with self.assertRaisesRegex(RuntimeError, 'version o rol'):
            self.run_node('server')

    def test_does_not_replace_a_different_existing_binary(self):
        node.BINARY.parent.mkdir(parents=True)
        node.BINARY.write_bytes(b'unknown binary')
        with self.assertRaisesRegex(RuntimeError, 'binario K3s diferente'):
            self.run_node('server')
        self.assertEqual(node.BINARY.read_bytes(), b'unknown binary')


if __name__ == '__main__':
    unittest.main()
