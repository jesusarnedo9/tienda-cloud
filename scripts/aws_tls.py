#!/usr/bin/env python3
"""Prepara HTTPS de laboratorio y exporta unicamente el certificado publico."""
import argparse
import hashlib
import json
import os
import re
import shlex
import ssl
import sys
from aws_k3s import ROOT, connection_context, remote_call
from remote.aws_tls_node import PUBLIC_FILES, configuration, private_write


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', default=os.path.expanduser('~/sesion-actual.pem'))
    parser.add_argument('--action', choices=('install', 'check', 'certificate'), default='check')
    args = parser.parse_args()
    print('Verificando inventario e identidad SSH antes de HTTPS...', flush=True)
    connection = connection_context(args.key)
    server = connection['nodes'][0]
    tools = json.loads((ROOT / 'infra/tools.lock.json').read_text())
    payload = {'action': args.action, 'public_ip': server['public_ip'], 'private_ip': server['private_ip'],
               'k3s_version': tools['k3s']['version']}
    if args.action == 'install':
        payload['files'] = {name: (ROOT / name).read_text() for name in PUBLIC_FILES}
        configuration(payload['files'])
    code = (ROOT / 'scripts/remote/aws_tls_node.py').read_text()
    result = remote_call(server, connection['key'], connection['hosts'], 'sudo -n python3 -c ' + shlex.quote(code),
                         payload, timeout=600, capture=args.action == 'certificate')
    if args.action == 'certificate':
        details = json.loads(result)
    else:
        summary = json.loads(remote_call(server, connection['key'], connection['hosts'],
            'sudo -n cat /var/lib/tienda-cloud/tls/summary.json', capture=True, timeout=30))
        private_write(connection['state'] / 'tls-summary.json', (json.dumps(summary, indent=2) + '\n').encode())
        details = json.loads(remote_call(server, connection['key'], connection['hosts'],
            'sudo -n cat /var/lib/tienda-cloud/tls/owner.json', capture=True, timeout=30))
        details['certificate_pem'] = remote_call(server, connection['key'], connection['hosts'],
            'sudo -n cat /var/lib/tienda-cloud/tls/server.crt', capture=True, timeout=30) + '\n'
    pem = details['certificate_pem']
    if len(pem) > 16384 or not re.fullmatch(r'-----BEGIN CERTIFICATE-----\n(?:[A-Za-z0-9+/=]+\n)+-----END CERTIFICATE-----\n?', pem):
        raise ValueError('El servidor no devolvio un certificado publico valido.')
    fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
    if details.get('public_ip') != server['public_ip'] or fingerprint != details.get('certificate_sha256'):
        raise ValueError('El certificado exportado no coincide con el registro del servidor.')
    private_write(connection['state'] / 'tienda-cloud.crt', pem.encode())
    print('Certificado publico guardado en output/aws/tienda-cloud.crt; la clave privada permanece en EC2.', flush=True)
    print('SHA256 del certificado: ' + fingerprint, flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error HTTPS: ' + str(error), file=sys.stderr)
        sys.exit(1)
