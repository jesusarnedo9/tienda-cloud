"""Pruebas de la sesion unificada sin recursos reales de AWS."""
from contextlib import nullcontext
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import aws_session as session

FINGERPRINT = ':'.join(['ab'] * 20)
ACCOUNT = '123456789012'


def plan_fixture():
    return {'planned_values': {'root_module': {'resources': [
        {'address': 'aws_vpc.project', 'values': {'tags_all': {'Project': 'tienda-cloud'}}}]}},
        'resource_changes': [
            {'mode': 'managed', 'address': 'aws_instance.server', 'change': {'actions': ['create']}},
            {'mode': 'managed', 'address': 'aws_instance.workers[0]', 'change': {'actions': ['create']}},
            {'mode': 'data', 'address': 'data.aws_ami.linux', 'change': {'actions': ['read']}}]}


class PreflightTests(unittest.TestCase):
    def test_selects_only_the_pair_matching_the_local_fingerprint(self):
        pairs = [{'KeyName': 'old-key', 'KeyFingerprint': ':'.join(['cd'] * 20)},
                 {'KeyName': 'current-key', 'KeyFingerprint': FINGERPRINT.upper()}]
        self.assertEqual(session.select_key_pair(pairs, {FINGERPRINT}), 'current-key')
        with self.assertRaises(ValueError):
            session.select_key_pair(pairs, {FINGERPRINT}, 'old-key')

    def test_ambiguous_key_names_require_explicit_selection(self):
        pairs = [{'KeyName': name, 'KeyFingerprint': FINGERPRINT} for name in ('one', 'two')]
        with self.assertRaises(ValueError):
            session.select_key_pair(pairs, {FINGERPRINT})
        self.assertEqual(session.select_key_pair(pairs, {FINGERPRINT}, 'two'), 'two')

    def test_ed25519_padding_is_accepted_without_changing_case(self):
        public = 'SHA256:AbCDef123'
        self.assertEqual(session.select_key_pair([{'KeyName': 'test', 'KeyFingerprint': public + '='}], {public}), 'test')
        with self.assertRaises(ValueError):
            session.select_key_pair([{'KeyName': 'test', 'KeyFingerprint': public.lower()}], {public})

    def test_failed_key_conversion_never_accepts_hash_of_empty_input(self):
        producer = mock.Mock()
        producer.stdout = io.BytesIO(b'')
        producer.returncode = 1
        producer.poll.return_value = 1
        digest = subprocess.CompletedProcess([], 0, ('(stdin)= ' + FINGERPRINT).encode(), b'')
        with mock.patch.object(session.subprocess, 'Popen', return_value=producer), \
             mock.patch.object(session.subprocess, 'run', return_value=digest), self.assertRaises(RuntimeError):
            session.openssl_fingerprint(Path('/private/key.pem'), 'sha1')
        self.assertTrue(producer.stdout.closed)

    def test_unknown_vpc_without_state_stops_instead_of_duplicating_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'missing.tfstate'
            session.ensure_tracked_vpcs([], path, ACCOUNT)
            with self.assertRaisesRegex(ValueError, 'sin su estado'):
                session.ensure_tracked_vpcs([{'VpcId': 'vpc-owned'}], path, ACCOUNT)

    def test_owned_state_is_accepted_and_foreign_account_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state.json'
            state = {'resources': [{'type': 'aws_vpc', 'name': 'project', 'instances': [
                {'attributes': {'id': 'vpc-owned', 'owner_id': ACCOUNT}}]}]}
            path.write_text(json.dumps(state))
            session.ensure_tracked_vpcs([{'VpcId': 'vpc-owned'}], path, ACCOUNT)
            with self.assertRaisesRegex(ValueError, 'otra cuenta'):
                session.ensure_tracked_vpcs([{'VpcId': 'vpc-owned'}], path, '999999999999')


class SessionPlanTests(unittest.TestCase):
    def test_initial_plan_and_readonly_data_sources_are_accepted(self):
        self.assertEqual(session.validate_session_plan(plan_fixture()), 2)

    def test_instance_or_network_replacement_requires_manual_review(self):
        for address in ('aws_instance.server', 'aws_subnet.public', 'aws_security_group.nodes'):
            plan = plan_fixture()
            plan['resource_changes'][0] = {'mode': 'managed', 'address': address,
                                          'change': {'actions': ['delete', 'create']}}
            with self.subTest(address=address), self.assertRaisesRegex(ValueError, 'reemplaza'):
                session.validate_session_plan(plan)

    def test_ip_rules_can_be_updated_without_replacing_nodes(self):
        plan = plan_fixture()
        plan['resource_changes'].append({'mode': 'managed',
            'address': 'aws_vpc_security_group_ingress_rule.ssh["8.8.8.8/32"]', 'change': {'actions': ['delete']}})
        self.assertEqual(session.validate_session_plan(plan), 3)

    def test_unknown_resource_or_unowned_vpc_is_rejected(self):
        plan = plan_fixture()
        plan['resource_changes'][0]['address'] = 'aws_iam_role.unrelated'
        with self.assertRaises(ValueError):
            session.validate_session_plan(plan)
        plan = plan_fixture()
        plan['planned_values']['root_module']['resources'][0]['values']['tags_all']['Project'] = 'another-project'
        with self.assertRaises(ValueError):
            session.validate_session_plan(plan)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'tienda-cloud'
        self.root.mkdir()
        self.key = Path(self.temp.name) / 'session.pem'
        self.key.write_text('test fixture, never a real private key')
        self.calls = []

    def run_workflow(self, apply=False, failure=None, fingerprints=None, backup_failure=False):
        args = ['aws_session.py', '--region', 'us-east-1', '--key', str(self.key), '--web-ip', '8.8.8.8']
        if apply:
            args.append('--apply')
        def read(region, service, operation, *arguments):
            if operation == 'get-caller-identity':
                return {'Account': ACCOUNT}
            if operation == 'describe-key-pairs':
                return {'KeyPairs': [{'KeyName': 'vockey', 'KeyFingerprint': FINGERPRINT}]}
            if operation == 'describe-vpcs':
                return {'Vpcs': []}
            raise AssertionError(operation)
        def run(command, **kwargs):
            self.calls.append(command)
            if 'show' in command:
                return subprocess.CompletedProcess(command, 0, json.dumps(plan_fixture()).encode(), b'')
            if failure and any(str(value).endswith(failure) for value in command):
                raise subprocess.CalledProcessError(1, command)
            return subprocess.CompletedProcess(command, 0)
        with mock.patch.object(session, 'ROOT', self.root), mock.patch.object(session, 'session_lock', return_value=nullcontext()), \
             mock.patch.object(session.sys, 'argv', args), mock.patch.object(session, 'aws_read', side_effect=read), \
             mock.patch.object(session.shutil, 'which', return_value='/tool'), \
             mock.patch.object(session, 'key_fingerprints', return_value=fingerprints or {FINGERPRINT}), \
             mock.patch.object(session.subprocess, 'run', side_effect=run), \
             mock.patch.object(session, 'backup_session', side_effect=RuntimeError('test') if backup_failure else None) as backup, \
             mock.patch('builtins.print'):
            try:
                session.main()
            finally:
                self.backup_calls = backup.call_count

    def test_wrong_pem_stops_before_plan_or_apply(self):
        with self.assertRaises(ValueError):
            self.run_workflow(apply=True, fingerprints={'wrong'})
        self.assertEqual(self.calls, [])
        self.assertEqual(self.backup_calls, 0)

    def test_default_mode_only_prepares_the_plan(self):
        self.run_workflow()
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[0][0], 'bash')
        self.assertIn('show', self.calls[1])
        self.assertEqual(self.backup_calls, 0)

    def test_apply_reuses_existing_steps_in_order_then_backs_up(self):
        self.run_workflow(apply=True)
        steps = [Path(command[1]).name for command in self.calls if command[0] == sys.executable]
        self.assertEqual(steps, ['aws_k3s.py', 'aws_deploy.py', 'aws_tls.py', 'aws_web.py'])
        self.assertTrue(any('apply' in command for command in self.calls))
        self.assertEqual(self.backup_calls, 1)

    def test_partial_failure_stops_later_steps_and_backs_up(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_workflow(apply=True, failure='aws_k3s.py')
        self.assertFalse(any(str(value).endswith('aws_deploy.py') for command in self.calls for value in command))
        self.assertEqual(self.backup_calls, 1)

    def test_failed_tls_check_stops_before_opening_the_public_ports(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_workflow(apply=True, failure='aws_tls.py')
        self.assertFalse(any(str(value).endswith('aws_web.py') for command in self.calls for value in command))
        self.assertEqual(self.backup_calls, 1)

    def test_backup_failure_is_reported_instead_of_silent_success(self):
        with self.assertRaisesRegex(RuntimeError, 'falta guardar'):
            self.run_workflow(apply=True, backup_failure=True)


class BackupTests(unittest.TestCase):
    def test_exports_private_state_outside_repo_without_printing_its_contents(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'tienda-cloud'
            state_dir = root / 'output/aws'
            state_dir.mkdir(parents=True)
            summary = b'{"checks": ["public-result"]}'
            (state_dir / 'deploy-summary.json').write_bytes(summary)
            state = b'{"version":4,"lineage":"test-lineage","private":"never print this"}'
            with mock.patch.object(session.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, state, b'')), \
                 mock.patch('builtins.print') as output:
                session.backup_session(root)
            exported = root.parent / 'terraform-estado.json'
            self.assertEqual(exported.read_bytes(), state)
            self.assertEqual(exported.stat().st_mode & 0o777, 0o600)
            self.assertEqual((root.parent / 'resumen-despliegue.json').read_bytes(), summary)
            self.assertEqual(len(list((state_dir / 'backups').glob('*/terraform-estado.json'))), 1)
            self.assertNotIn('never print this', repr(output.call_args_list))


if __name__ == '__main__':
    unittest.main()
