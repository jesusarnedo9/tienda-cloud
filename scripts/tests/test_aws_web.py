"""Limites del plan HTTP; estas pruebas no consultan AWS."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import aws_web

GROUP = 'sg-0123456789abcdef0'
CIDR = '8.8.8.8/32'
ADDRESS = 'aws_vpc_security_group_ingress_rule.web["' + CIDR + '"]'


def fixture():
    planned = [{'address': 'aws_security_group.server', 'values': {'id': GROUP}}]
    changes = []
    for name, port in (('web', 80), ('web_https', 443)):
        address = 'aws_vpc_security_group_ingress_rule.' + name + '["' + CIDR + '"]'
        rule = {'security_group_id': GROUP, 'ip_protocol': 'tcp', 'from_port': port, 'to_port': port, 'cidr_ipv4': CIDR}
        planned.append({'address': address, 'values': copy.deepcopy(rule)})
        changes.append({'mode': 'managed', 'address': address, 'change': {'actions': ['create'], 'after': rule}})
    changes.extend([{'mode': 'managed', 'address': 'aws_instance.server', 'change': {'actions': ['no-op']}},
                    {'mode': 'data', 'address': 'data.aws_ami.linux', 'change': {'actions': ['read']}}])
    return {'planned_values': {'root_module': {'resources': planned}}, 'resource_changes': changes}


class WebPlanTests(unittest.TestCase):
    def test_accepts_only_a_public_ipv4_not_a_network_or_private_address(self):
        self.assertEqual(aws_web.public_cidr('8.8.8.8'), CIDR)
        for value in ('0.0.0.0/0', '10.0.0.1', '127.0.0.1', '224.0.0.1', '::1'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                aws_web.public_cidr(value)

    def test_accepts_only_the_http_and_https_rules_and_a_no_change_plan(self):
        value = fixture()
        self.assertEqual(aws_web.validate_web_plan(value, CIDR), 2)
        value['resource_changes'][0]['change']['actions'] = ['no-op']
        value['resource_changes'][1]['change']['actions'] = ['no-op']
        self.assertEqual(aws_web.validate_web_plan(value, CIDR), 0)

    def test_rejects_instance_mutations_or_other_managed_changes(self):
        for actions in (['update'], ['delete', 'create'], ['delete']):
            value = fixture()
            value['resource_changes'][2]['change']['actions'] = actions
            with self.subTest(actions=actions), self.assertRaisesRegex(ValueError, 'otros recursos'):
                aws_web.validate_web_plan(value, CIDR)

    def test_rejects_a_wider_rule_different_port_protocol_or_group(self):
        for field, changed in (('cidr_ipv4', '0.0.0.0/0'), ('from_port', 22), ('to_port', 443),
                               ('ip_protocol', '-1'), ('security_group_id', 'sg-fffffffffffffffff')):
            value = fixture()
            value['resource_changes'][0]['change']['after'][field] = changed
            with self.subTest(field=field), self.assertRaises(ValueError):
                aws_web.validate_web_plan(value, CIDR)

    def test_allows_replacing_only_previous_owned_web_rules(self):
        value = fixture()
        old = copy.deepcopy(value['resource_changes'][0])
        old['address'] = 'aws_vpc_security_group_ingress_rule.web["1.1.1.1/32"]'
        old['change'] = {'actions': ['delete'], 'before': copy.deepcopy(old['change']['after'])}
        old['change']['before']['cidr_ipv4'] = '1.1.1.1/32'
        value['resource_changes'].append(old)
        self.assertEqual(aws_web.validate_web_plan(value, CIDR), 3)
        old['change']['before']['from_port'] = 22
        with self.assertRaises(ValueError):
            aws_web.validate_web_plan(value, CIDR)

    def test_rejects_missing_https_or_unrequested_addresses(self):
        value = fixture()
        value['planned_values']['root_module']['resources'].pop()
        with self.assertRaises(ValueError):
            aws_web.validate_web_plan(value, CIDR)
        value = fixture()
        value['resource_changes'][1]['address'] = 'aws_vpc_security_group_ingress_rule.web_https["1.1.1.1/32"]'
        with self.assertRaises(ValueError):
            aws_web.validate_web_plan(value, CIDR)

    def test_apply_is_never_called_when_the_plan_changes_an_instance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'output/aws'
            state.mkdir(parents=True)
            session = state / 'session.tfvars.json'
            original = {'region': 'us-east-1', 'expected_account_id': '123456789012', 'existing_key_pair_name': 'lab-test'}
            session.write_text(json.dumps(original))
            value = fixture()
            value['resource_changes'][2]['change']['actions'] = ['delete', 'create']
            responses = [subprocess.CompletedProcess([], 0),
                         subprocess.CompletedProcess([], 0, json.dumps(value).encode(), b'')]
            with mock.patch.object(aws_web, 'ROOT', root), mock.patch.object(aws_web, 'aws_read', return_value={'Account': '123456789012'}), \
                 mock.patch.object(aws_web.sys, 'argv', ['aws_web.py', '8.8.8.8', '--apply']), \
                 mock.patch.object(aws_web.subprocess, 'run', side_effect=responses) as run, self.assertRaises(ValueError):
                aws_web.main()
            self.assertFalse(any('apply' in call.args[0] for call in run.call_args_list))
            self.assertEqual(json.loads(session.read_text()), original)


if __name__ == '__main__':
    unittest.main()
