"""Controles del monitoreo sin AWS ni cambios en un cluster."""
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from remote import aws_monitoring_node as node

ROOT = Path(__file__).resolve().parents[2]


def configuration():
    tools = json.loads((ROOT / 'infra/tools.lock.json').read_text())
    files = {name: (ROOT / name).read_text() for name in node.PUBLIC_FILES}
    return tools['helm'], tools['monitoring'], files


class ConfigurationTests(unittest.TestCase):
    def test_versioned_configuration_obeys_the_same_runtime_guard(self):
        values, dashboard = node.validate_configuration(*configuration())
        self.assertEqual(dashboard['uid'], 'tienda-cloud')
        self.assertEqual(values['grafana']['service']['type'], 'ClusterIP')

    def test_plain_password_public_services_and_legacy_token_are_rejected(self):
        for change in ('password', 'public', 'host', 'legacy', 'plugins'):
            helm, spec, files = configuration()
            values = json.loads(files[node.PUBLIC_FILES[0]])
            if change == 'password':
                values['grafana']['adminPassword'] = 'must-not-be-in-git'
            elif change == 'public':
                values['prometheus']['service']['type'] = 'LoadBalancer'
            elif change == 'host':
                values['prometheus-node-exporter']['hostNetwork'] = True
            elif change == 'legacy':
                values['prometheus']['serviceAccount']['createTokenSecret'] = True
            else:
                values['grafana']['env']['GF_PLUGINS_PREINSTALL_DISABLED'] = 'false'
            files[node.PUBLIC_FILES[0]] = json.dumps(values)
            with self.subTest(change=change), self.assertRaises(ValueError):
                node.validate_configuration(helm, spec, files)

    def test_changed_image_digest_is_rejected(self):
        helm, spec, files = configuration()
        values = json.loads(files[node.PUBLIC_FILES[0]])
        values['grafana']['image']['sha'] = 'a' * 64
        files[node.PUBLIC_FILES[0]] = json.dumps(values)
        with self.assertRaises(ValueError):
            node.validate_configuration(helm, spec, files)

    def test_chart_from_another_origin_is_rejected(self):
        helm, spec, files = configuration()
        spec['chart_url'] = 'https://example.invalid/chart.tgz'
        with self.assertRaises(ValueError):
            node.validate_configuration(helm, spec, files)


class FileTests(unittest.TestCase):
    def test_bad_download_does_not_replace_a_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'chart.tgz'
            target.write_bytes(b'previous')
            with mock.patch.object(node.urllib.request, 'urlopen', return_value=io.BytesIO(b'changed')), \
                 self.assertRaisesRegex(RuntimeError, 'SHA256'):
                node.download({'url': 'https://example.invalid', 'sha256': 'a' * 64}, target)
            self.assertEqual(target.read_bytes(), b'previous')

    def test_helm_extracts_only_the_expected_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / 'owned'
            state.mkdir()
            archive = state / 'helm.tar.gz'
            with tarfile.open(archive, 'w:gz') as target:
                for name in ('linux-amd64/helm', '../outside'):
                    member = tarfile.TarInfo(name)
                    member.size = 4
                    target.addfile(member, io.BytesIO(b'test'))
            helm, _, _ = configuration()
            with mock.patch.object(node, 'STATE', state), mock.patch.object(node, 'download'):
                binary = node.ensure_helm(helm)
            self.assertEqual(binary.read_bytes(), b'test')
            self.assertFalse((state.parent / 'outside').exists())


class CredentialTests(unittest.TestCase):
    def test_generates_once_and_preserves_matching_credentials(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(node, 'STATE', Path(directory)), \
             mock.patch.object(node, 'get_object', return_value=None) as get, mock.patch.object(node, 'apply') as apply:
            node.ensure_credentials()
            before = (Path(directory) / 'credentials.json').read_bytes()
            get.return_value = {'data': apply.call_args.args[0]['data']}
            node.ensure_credentials()
            self.assertEqual((Path(directory) / 'credentials.json').read_bytes(), before)
            self.assertEqual((Path(directory) / 'credentials.json').stat().st_mode & 0o777, 0o600)

    def test_existing_secret_without_its_private_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(node, 'STATE', Path(directory)), \
             mock.patch.object(node, 'get_object', return_value={'data': {'protected': 'value'}}), \
             mock.patch.object(node, 'apply') as apply, self.assertRaisesRegex(RuntimeError, 'No se reemplazaron'):
            node.ensure_credentials()
        apply.assert_not_called()

    def test_mismatched_secret_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'credentials.json').write_text(json.dumps({'username': 'admin', 'password': 'x' * 40}))
            with mock.patch.object(node, 'STATE', path), mock.patch.object(node, 'get_object', return_value={'data': {}}), \
                 mock.patch.object(node, 'apply') as apply, self.assertRaisesRegex(RuntimeError, 'No se reemplazo'):
                node.ensure_credentials()
            apply.assert_not_called()

    def test_kubectl_error_does_not_echo_private_secret_data(self):
        failure = subprocess.CompletedProcess([], 1, b'', b'private-password-must-not-be-printed')
        with mock.patch.object(node.subprocess, 'run', return_value=failure), self.assertRaises(RuntimeError) as error:
            node.kube(['apply', '-f', '-'], {'kind': 'Secret', 'data': {'password': 'private'}})
        self.assertNotIn('private-password', str(error.exception))


class MetricsTests(unittest.TestCase):
    def test_missing_series_is_not_reported_as_success(self):
        with mock.patch.object(node, 'query', return_value=[]):
            self.assertEqual(node.scalar('count(node_uname_info)'), 0)

    def test_checks_nodes_replicas_container_metrics_and_the_grafana_datasource(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'credentials.json').write_text(json.dumps({'username': 'admin', 'password': 'x' * 40}))
            def kube(arguments, **kwargs):
                return json.dumps({'items': [{}, {}]}) if arguments[1] == 'nodes' else json.dumps({'spec': {'replicas': 3}})
            forward = mock.Mock()
            with mock.patch.object(node, 'STATE', state), mock.patch.object(node, 'kube', side_effect=kube), \
                 mock.patch.object(node, 'scalar', side_effect=[2, 3, 9]), \
                 mock.patch.object(node, 'http_json', side_effect=[{'database': 'ok'}, {'dashboard': {'uid': 'tienda-cloud'}}, {'status': 'OK'}]), \
                 mock.patch.object(node.subprocess, 'Popen', return_value=forward):
                report = node.check_metrics()
            self.assertEqual(report['nodes_with_metrics'], 2)
            self.assertEqual(report['web_available_replicas_in_prometheus'], 3)
            self.assertEqual(report['grafana_datasource_health'], 'OK')
            self.assertEqual(forward.terminate.call_count, 2)

    def test_foreign_monitoring_namespace_is_rejected_before_install(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(node, 'STATE', Path(directory)), \
             mock.patch.object(node, 'get_object', return_value={'metadata': {'name': 'monitoring'}}), \
             mock.patch.object(node, 'apply') as apply, self.assertRaisesRegex(RuntimeError, 'no pertenece'):
            node.install(*configuration())
        apply.assert_not_called()


if __name__ == '__main__':
    unittest.main()
