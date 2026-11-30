#!/usr/bin/env python3
"""Instala y consulta el monitoreo sobre el servidor propio del laboratorio."""
import argparse
import json
from pathlib import Path
import shlex
import sys

from aws_k3s import ROOT, connection_context, remote_call
from remote.aws_monitoring_node import PUBLIC_FILES, private_write, validate_configuration


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', default=str(Path.home() / 'sesion-actual.pem'))
    parser.add_argument('--action', choices=('install', 'status', 'diagnose', 'check', 'access'), default='status')
    args = parser.parse_args()
    connection = connection_context(args.key)
    tools = json.loads((ROOT / 'infra/tools.lock.json').read_text())
    payload = {'action': args.action, 'k3s_version': tools['k3s']['version']}
    if args.action == 'install':
        payload.update({'helm': tools['helm'], 'monitoring': tools['monitoring'],
                        'files': {name: (ROOT / name).read_text() for name in PUBLIC_FILES}})
        validate_configuration(payload['helm'], payload['monitoring'], payload['files'])
    code = (ROOT / 'scripts/remote/aws_monitoring_node.py').read_text()
    server = connection['nodes'][0]
    result = remote_call(server, connection['key'], connection['hosts'], 'sudo -n python3 -c ' + shlex.quote(code),
                         payload, timeout=1800, capture=args.action == 'access')
    if args.action == 'access':
        private_write(connection['state'] / 'grafana-access.json', (json.dumps(json.loads(result), indent=2) + '\n').encode())
        print('Acceso privado guardado en output/aws/grafana-access.json. No lo publiques ni lo pegues en el chat.', flush=True)
    if args.action in ('install', 'check'):
        summary = json.loads(remote_call(server, connection['key'], connection['hosts'],
            'sudo -n cat /var/lib/tienda-cloud/monitoring/summary.json', capture=True, timeout=30))
        (connection['state'] / 'monitoring-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
        print('Evidencia sin credenciales: output/aws/monitoring-summary.json', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error monitoreo: ' + str(error), file=sys.stderr)
        sys.exit(1)
