#!/usr/bin/env python3
"""Instala, consulta o sincroniza Argo CD sobre el servidor propio del laboratorio."""
import argparse
import json
from pathlib import Path
import re
import shlex
import sys
import urllib.request

from aws_k3s import ROOT, connection_context, remote_call
from remote.aws_argocd_node import PUBLIC_FILES, private_write, validate_bundle, validate_spec

API = 'https://api.github.com/repos/jesusarnedo9/tienda-cloud'


def github_json(path):
    request = urllib.request.Request(API + path, headers={'Accept': 'application/vnd.github+json',
                                                         'User-Agent': 'tienda-cloud-gitops'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def approved_main_revision():
    revision = github_json('/commits/main')['sha']
    if not re.fullmatch(r'[a-f0-9]{40}', revision):
        raise ValueError('GitHub no devolvio un commit valido.')
    runs = github_json('/actions/workflows/ci.yml/runs?branch=main&event=push&per_page=20')['workflow_runs']
    matching = [run for run in runs if run.get('head_sha') == revision and run.get('event') == 'push'
                and run.get('head_branch') == 'main']
    latest = max(matching, key=lambda run: (run['run_number'], run.get('run_attempt', 1)), default=None)
    if not latest or latest.get('status') != 'completed' or latest.get('conclusion') != 'success':
        raise RuntimeError('La pipeline CI del main actual aun no termino correctamente. No se solicito el sync.')
    return revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', default=str(Path.home() / 'sesion-actual.pem'))
    parser.add_argument('--action', choices=('install', 'status', 'sync', 'access'), default='status')
    args = parser.parse_args()
    revision = approved_main_revision() if args.action == 'sync' else None
    connection = connection_context(args.key)
    tools = json.loads((ROOT / 'infra/tools.lock.json').read_text())
    payload = {'action': args.action, 'k3s_version': tools['k3s']['version']}
    if args.action == 'install':
        payload['argocd'] = tools['argocd']
        payload['files'] = {name: (ROOT / name).read_text() for name in PUBLIC_FILES}
        validate_spec(payload['argocd'])
        validate_bundle(payload['files'])
    if revision:
        payload['revision'] = revision
        print('Sync manual del commit con CI aprobada: ' + revision, flush=True)
    code = (ROOT / 'scripts/remote/aws_argocd_node.py').read_text()
    server = connection['nodes'][0]
    result = remote_call(server, connection['key'], connection['hosts'], 'sudo -n python3 -c ' + shlex.quote(code),
                         payload, timeout=1800, capture=args.action == 'access')
    if args.action == 'access':
        details = json.loads(result)
        identities = json.loads((connection['state'] / 'ssh-identities.json').read_text())
        identity = next(item for item in identities if item['instance_id'] == server['instance_id'])
        details.update({'server_public_ip': server['public_ip'], 'ssh_host_fingerprint': identity['fingerprint']})
        private_write(connection['state'] / 'argocd-access.json', (json.dumps(details, indent=2) + '\n').encode())
        print('Acceso privado guardado en output/aws/argocd-access.json. Abrilo desde Files; no lo publiques ni lo pegues en el chat.', flush=True)
    if args.action == 'sync':
        result = json.loads(remote_call(server, connection['key'], connection['hosts'],
            'sudo -n cat /var/lib/tienda-cloud/argocd/sync-summary.json', capture=True, timeout=30))
        (connection['state'] / 'gitops-summary.json').write_text(json.dumps(result, indent=2) + '\n')
        print('Evidencia sin credenciales: output/aws/gitops-summary.json', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error GitOps: ' + str(error), file=sys.stderr)
        sys.exit(1)
