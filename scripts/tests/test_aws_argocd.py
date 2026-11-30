"""Permisos, procedencia y sincronizacion GitOps sin AWS ni un cluster real."""
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aws_argocd as helper
from remote import aws_argocd_node as node
from remote import aws_deploy_node as deploy


def spec_fixture():
    commit = 'a' * 40
    files = {}
    for name in ('namespace-install.yaml', 'application-crd.yaml', 'appproject-crd.yaml', 'applicationset-crd.yaml'):
        files[name] = {'url': 'https://raw.githubusercontent.com/argoproj/argo-cd/' + commit + '/manifests/' +
                      ('crds/' if name.endswith('-crd.yaml') else '') + name, 'sha256': 'b' * 64}
    origins = ('quay.io/argoproj/argocd:v3.6.3', 'ghcr.io/dexidp/dex:v2.46.0',
               'public.ecr.aws/docker/library/redis:8.10.1-alpine')
    return {'version': 'v3.6.3', 'source_commit': commit, 'files': files,
            'images': {name: name.rsplit(':', 1)[0] + '@sha256:' + 'c' * 64 for name in origins}}


def platform_fixture():
    items = [{'kind': 'ConfigMap', 'metadata': {'name': name}} for name in ('argocd-cm', 'argocd-cmd-params-cm')]
    for name in ('argocd-application-controller', 'argocd-repo-server', 'argocd-server',
                 'argocd-applicationset-controller', 'argocd-notifications-controller', 'argocd-dex-server', 'argocd-redis'):
        items.append({'kind': 'StatefulSet' if name.endswith('application-controller') else 'Deployment',
            'metadata': {'name': name}, 'spec': {'template': {'spec': {'containers': [
                {'name': 'main', 'image': 'quay.io/argoproj/argocd:v3.6.3'}]}}}})
    items.append({'kind': 'Secret', 'metadata': {'name': 'argocd-secret'}})
    items.append({'kind': 'Service', 'metadata': {'name': 'argocd-server'}, 'spec': {'type': 'ClusterIP'}})
    return {'apiVersion': 'v1', 'kind': 'List', 'items': items}


def bundle_fixture():
    metadata = {'name': 'tienda-cloud', 'namespace': 'argocd'}
    destination = {'namespace': 'tienda-cloud', 'server': 'https://kubernetes.default.svc'}
    project = {'kind': 'AppProject', 'metadata': dict(metadata), 'spec': {
        'sourceRepos': [node.REPOSITORY], 'destinations': [destination], 'clusterResourceWhitelist': [],
        'clusterResourceBlacklist': [{'group': '*', 'kind': '*'}],
        'namespaceResourceWhitelist': [{'group': g, 'kind': k} for g, k in [('', 'ConfigMap'), ('', 'Service'),
            ('apps', 'Deployment'), ('networking.k8s.io', 'Ingress')]]}}
    app = {'kind': 'Application', 'metadata': dict(metadata), 'spec': {'project': 'tienda-cloud',
        'source': {'repoURL': node.REPOSITORY, 'targetRevision': 'main', 'path': 'deploy/kubernetes/gitops'},
        'destination': destination, 'syncPolicy': {'syncOptions': ['FailOnSharedResource=true']}}}
    permissions = []
    for account in ('argocd-application-controller', 'argocd-server'):
        name = 'tienda-cloud-' + account
        permissions.extend([{'kind': 'Role', 'metadata': {'name': name, 'namespace': 'tienda-cloud'},
                             'rules': [{'apiGroups': ['apps'], 'resources': ['deployments'], 'verbs': ['get', 'list', 'watch']}]},
            {'kind': 'RoleBinding', 'metadata': {'name': name, 'namespace': 'tienda-cloud'},
             'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': name},
             'subjects': [{'kind': 'ServiceAccount', 'name': account, 'namespace': 'argocd'}]}])
    return {name: json.dumps(doc) for name, doc in zip(node.PUBLIC_FILES,
            (project, app, {'kind': 'List', 'items': permissions}))}


class ProvenanceTests(unittest.TestCase):
    def test_official_version_urls_and_digests_are_required(self):
        node.validate_spec(spec_fixture())
        spec = spec_fixture()
        spec['files']['namespace-install.yaml']['url'] = 'https://example.invalid/manifest'
        with self.assertRaises(ValueError):
            node.validate_spec(spec)
        spec = spec_fixture()
        spec['images']['quay.io/argoproj/argocd:v3.6.3'] = 'other/image:latest'
        with self.assertRaises(ValueError):
            node.validate_spec(spec)

    def test_corrupt_download_does_not_replace_the_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'manifest.yaml'
            file.write_bytes(b'previous')
            with mock.patch.object(node.urllib.request, 'urlopen', return_value=io.BytesIO(b'corrupted')):
                with self.assertRaisesRegex(RuntimeError, 'SHA256'):
                    node.download({'url': 'https://example.invalid', 'sha256': 'a' * 64}, file)
            self.assertEqual(file.read_bytes(), b'previous')

    def test_kubectl_consecutive_json_documents_are_read_as_one_list(self):
        result = node.json_documents('{"kind":"Service"}\n{"kind":"ConfigMap"}\n')
        self.assertEqual([item['kind'] for item in result['items']], ['Service', 'ConfigMap'])
        self.assertEqual(node.json_documents(json.dumps(result)), result)


class PlatformTests(unittest.TestCase):
    def test_all_images_are_pinned_and_services_stay_internal(self):
        document = node.configure_platform(platform_fixture(), spec_fixture())
        pods = [item for item in document['items'] if item['kind'] in ('Deployment', 'StatefulSet')]
        self.assertEqual(len(pods), 7)
        for item in pods:
            self.assertEqual(item['metadata']['namespace'], 'argocd')
            self.assertIn('@sha256:', item['spec']['template']['spec']['containers'][0]['image'])
        config = next(item for item in document['items'] if item['metadata']['name'] == 'argocd-cm')
        self.assertEqual(config['data']['application.resourceTrackingMethod'], 'annotation')
        self.assertNotIn('Secret', config['data']['resource.inclusions'])

    def test_cluster_roles_and_public_services_are_rejected(self):
        for extra in ({'kind': 'ClusterRole', 'metadata': {'name': 'admin'}},
                      {'kind': 'Service', 'metadata': {'name': 'public'}, 'spec': {'type': 'LoadBalancer'}}):
            document = platform_fixture()
            document['items'].append(extra)
            with self.subTest(kind=extra['kind']), self.assertRaises(ValueError):
                node.configure_platform(document, spec_fixture())

    def test_unreviewed_images_are_rejected(self):
        document = platform_fixture()
        document['items'][2]['spec']['template']['spec']['containers'][0]['image'] = 'unknown:latest'
        with self.assertRaises(ValueError):
            node.configure_platform(document, spec_fixture())

    def test_cluster_registration_has_no_exported_token_or_cluster_permissions(self):
        secret = node.cluster_registration()['stringData']
        self.assertEqual(secret['namespaces'], 'tienda-cloud')
        self.assertEqual(secret['clusterResources'], 'false')
        self.assertNotIn('bearerToken', secret['config'])
        self.assertFalse(json.loads(secret['config'])['tlsClientConfig']['insecure'])


class ScopeTests(unittest.TestCase):
    def test_versioned_bundle_and_tool_lock_obey_the_same_guards(self):
        root = Path(__file__).resolve().parents[2]
        files = {name: (root / name).read_text() for name in node.PUBLIC_FILES}
        node.validate_bundle(files)
        node.validate_spec(json.loads((root / 'infra/tools.lock.json').read_text())['argocd'])

    def test_expected_bundle_is_accepted(self):
        self.assertEqual(len(node.validate_bundle(bundle_fixture())), 3)

    def test_foreign_destinations_automation_and_cascade_delete_are_rejected(self):
        for change in ('namespace', 'automated', 'finalizers', 'repository'):
            files = bundle_fixture()
            app = json.loads(files[node.PUBLIC_FILES[1]])
            if change == 'namespace':
                app['spec']['destination']['namespace'] = 'kube-system'
            elif change == 'automated':
                app['spec']['syncPolicy']['automated'] = {'prune': True}
            elif change == 'finalizers':
                app['metadata']['finalizers'] = ['resources-finalizer.argocd.argoproj.io']
            else:
                app['spec']['source']['repoURL'] = 'https://example.invalid/repo'
            files[node.PUBLIC_FILES[1]] = json.dumps(app)
            with self.subTest(change=change), self.assertRaises(ValueError):
                node.validate_bundle(files)

    def test_project_cannot_allow_secrets(self):
        files = bundle_fixture()
        project = json.loads(files[node.PUBLIC_FILES[0]])
        project['spec']['namespaceResourceWhitelist'].append({'group': '', 'kind': 'Secret'})
        files[node.PUBLIC_FILES[0]] = json.dumps(project)
        with self.assertRaises(ValueError):
            node.validate_bundle(files)

    def test_roles_cannot_write_database_secrets_or_cluster_objects(self):
        for kind, resource in [('Role', 'secrets'), ('Role', 'persistentvolumeclaims'), ('ClusterRole', 'deployments')]:
            files = bundle_fixture()
            permissions = json.loads(files[node.PUBLIC_FILES[2]])
            permissions['items'][0]['kind'] = kind
            permissions['items'][0]['rules'][0] = {'apiGroups': [''], 'resources': [resource], 'verbs': ['create']}
            files[node.PUBLIC_FILES[2]] = json.dumps(permissions)
            with self.subTest(resource=resource), self.assertRaises(ValueError):
                node.validate_bundle(files)

    def test_installer_refuses_foreign_namespace_before_applying_anything(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(node, 'STATE', Path(directory)), \
             mock.patch.object(node, 'get_object', return_value={'metadata': {'name': 'argocd'}}), \
             mock.patch.object(node, 'apply') as apply, self.assertRaisesRegex(RuntimeError, 'ajena'):
            node.install(spec_fixture(), bundle_fixture())
        apply.assert_not_called()

    def test_reinstall_preserves_existing_platform_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            spec = spec_fixture()
            (state / 'owner.json').write_text(json.dumps({'version': spec['version'], 'source_commit': spec['source_commit']}))
            def get(kind, name, namespace='argocd'):
                if kind == 'secret':
                    return {'metadata': {'name': name}, 'data': {'protected': 'must-stay'}}
                if kind == 'application':
                    return {'spec': {'project': 'tienda-cloud'}}
                return None
            def kube(arguments, **kwargs):
                return json.dumps(platform_fixture()) if arguments[0] == 'create' else ''
            with mock.patch.object(node, 'STATE', state), mock.patch.object(node, 'get_object', side_effect=get), \
                 mock.patch.object(node, 'download'), mock.patch.object(node, 'kube', side_effect=kube), \
                 mock.patch.object(node, 'apply') as apply, mock.patch('builtins.print'):
                node.install(spec, bundle_fixture())
            lists = [call.args[0] for call in apply.call_args_list if call.args[0].get('kind') == 'List']
            self.assertFalse(any(item['kind'] == 'Secret' for item in lists[0]['items']))


class PipelineGateTests(unittest.TestCase):
    def test_only_successful_ci_for_the_current_main_can_sync(self):
        revision = 'a' * 40
        run = {'head_sha': revision, 'event': 'push', 'head_branch': 'main', 'run_number': 1,
               'status': 'completed', 'conclusion': 'success'}
        with mock.patch.object(helper, 'github_json', side_effect=[{'sha': revision}, {'workflow_runs': [run]}]):
            self.assertEqual(helper.approved_main_revision(), revision)
        for change in ({'head_sha': 'b' * 40}, {'status': 'in_progress'}, {'conclusion': 'failure'}):
            invalid = dict(run, **change)
            with mock.patch.object(helper, 'github_json', side_effect=[{'sha': revision}, {'workflow_runs': [invalid]}]), \
                 self.assertRaises(RuntimeError):
                helper.approved_main_revision()

    def test_failed_retry_of_the_same_run_is_not_hidden_by_an_older_success(self):
        run = {'head_sha': 'a' * 40, 'event': 'push', 'head_branch': 'main', 'run_number': 10,
               'run_attempt': 1, 'status': 'completed', 'conclusion': 'success'}
        newer = dict(run, run_attempt=2, conclusion='failure')
        with mock.patch.object(helper, 'github_json', side_effect=[{'sha': 'a' * 40}, {'workflow_runs': [run, newer]}]), \
             self.assertRaises(RuntimeError):
            helper.approved_main_revision()


class OperationTests(unittest.TestCase):
    def test_old_success_is_not_mistaken_for_the_new_requested_operation(self):
        revision = 'a' * 40
        initial = json.loads(bundle_fixture()[node.PUBLIC_FILES[1]])
        old = {'status': {'operationState': {'phase': 'Succeeded', 'operation': {'info': []}},
                          'sync': {'status': 'Synced', 'revision': revision}, 'health': {'status': 'Healthy'}}}
        current = copy.deepcopy(old)
        current['status']['operationState']['operation']['info'] = [{'name': 'tienda-cloud-request', 'value': 'nonce'}]
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(node, 'STATE', Path(directory)), \
             mock.patch.object(node, 'get_object', side_effect=[initial, old, current]), \
             mock.patch.object(node, 'summary', return_value={'sync': 'Synced', 'health': 'Healthy'}), \
             mock.patch.object(node.uuid, 'uuid4', return_value=SimpleNamespace(hex='nonce')), \
             mock.patch.object(node, 'kube') as kube, mock.patch.object(node.time, 'sleep') as sleep:
            result = node.synchronize(revision)
        self.assertEqual(result['sync'], 'Synced')
        self.assertEqual(sleep.call_count, 1)
        operation = json.loads(kube.call_args.args[0][-1])['operation']
        self.assertFalse(operation['sync']['prune'])
        self.assertEqual(operation['sync']['revision'], revision)

    def test_changed_live_source_is_rejected_before_requesting_a_sync(self):
        app = json.loads(bundle_fixture()[node.PUBLIC_FILES[1]])
        app['spec']['source']['repoURL'] = 'https://example.invalid/repo'
        with mock.patch.object(node, 'get_object', return_value=app), mock.patch.object(node, 'kube') as kube, \
             self.assertRaisesRegex(RuntimeError, 'origen y destino'):
            node.synchronize('a' * 40)
        kube.assert_not_called()

    def test_active_operation_is_not_overwritten(self):
        app = json.loads(bundle_fixture()[node.PUBLIC_FILES[1]])
        app['operation'] = {'sync': {}}
        with mock.patch.object(node, 'get_object', return_value=app), mock.patch.object(node, 'kube') as kube, \
             self.assertRaisesRegex(RuntimeError, 'sincronizacion solicitada'):
            node.synchronize('a' * 40)
        kube.assert_not_called()


class AccessTests(unittest.TestCase):
    def test_initial_access_is_obtained_without_printing_the_password(self):
        with mock.patch.object(node, 'get_object', return_value={'data': {'password': 'dGVzdC1vbmx5'}}), \
             mock.patch('builtins.print') as output:
            details = node.access_details()
        self.assertEqual(details, {'username': 'admin', 'password': 'test-only', 'local_url': 'https://localhost:8090'})
        output.assert_not_called()

    def test_missing_initial_password_requires_the_existing_credentials(self):
        with mock.patch.object(node, 'get_object', return_value=None), self.assertRaises(RuntimeError):
            node.access_details()


class OwnershipTests(unittest.TestCase):
    def test_manual_deploy_remains_available_without_argocd(self):
        with mock.patch.object(deploy, 'kube', return_value='') as kube:
            deploy.ensure_manual_deploy_allowed()
        self.assertEqual(kube.call_count, 1)

    def test_manual_deploy_stops_once_the_application_is_registered(self):
        with mock.patch.object(deploy, 'kube', side_effect=['customresourcedefinition/applications.argoproj.io', 'application/tienda-cloud']), \
             self.assertRaisesRegex(RuntimeError, 'GitOps administra'):
            deploy.ensure_manual_deploy_allowed()


if __name__ == '__main__':
    unittest.main()
