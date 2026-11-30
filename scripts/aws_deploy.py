#!/usr/bin/env python3
"""Despliega la tienda en el servidor K3s del inventario aplicado de Terraform."""
import argparse
import json
from pathlib import Path
import shlex
import sys

from aws_k3s import ROOT, connection_context, remote_call
from remote.aws_deploy_node import PUBLIC_FILES, validate_release


def public_bundle(root):
    # Lista cerrada: no se envian .env, credenciales, claves ni el estado de Terraform.
    return {relative: (root / relative).read_text() for relative in PUBLIC_FILES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', default=str(Path.home() / '.ssh/labsuser.pem'))
    parser.add_argument('--action', choices=('deploy', 'check', 'status', 'diagnose'), default='deploy')
    args = parser.parse_args()
    connection = connection_context(args.key)
    release = json.loads((ROOT / 'deploy/releases/450f9e5.json').read_text())
    validate_release(release)
    payload = {'action': args.action, 'nodes': connection['nodes'],
               'k3s': json.loads((ROOT / 'infra/tools.lock.json').read_text())['k3s'], 'release': release}
    if args.action == 'deploy':
        payload['files'] = public_bundle(ROOT)
    code = (ROOT / 'scripts/remote/aws_deploy_node.py').read_text()
    command = 'sudo -n python3 -c ' + shlex.quote(code)
    server = connection['nodes'][0]
    remote_call(server, connection['key'], connection['hosts'], command, payload, timeout=1200)
    if args.action in ('deploy', 'check'):
        summary = json.loads(remote_call(server, connection['key'], connection['hosts'],
            'sudo -n cat /var/lib/tienda-cloud/app/deploy-summary.json', capture=True, timeout=30))
        destination = connection['state'] / 'deploy-summary.json'
        destination.write_text(json.dumps(summary, indent=2) + '\n')
        print('Evidencia sin credenciales: output/aws/deploy-summary.json', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error: ' + str(error), file=sys.stderr)
        sys.exit(1)
