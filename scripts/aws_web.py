#!/usr/bin/env python3
"""Prepara acceso HTTP por /32 y solo aplica si el plan modifica reglas web propias."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from aws_k3s import ROOT, aws_read


def public_cidr(value):
    address = ipaddress.IPv4Address(value)
    if not address.is_global or address.is_multicast:
        raise ValueError('Indica la IPv4 publica de tu computadora, sin /32 al final.')
    return str(address) + '/32'


def validate_web_plan(plan, cidr):
    resources = plan.get('planned_values', {}).get('root_module', {}).get('resources', [])
    groups = [item['values'].get('id') for item in resources if item['address'] == 'aws_security_group.server']
    if len(groups) != 1 or not re.fullmatch(r'sg-[a-f0-9]{8,17}', groups[0] or ''):
        raise ValueError('El plan no identifica el grupo existente del servidor.')
    group = groups[0]
    planned = [item for item in resources if item['address'].startswith('aws_vpc_security_group_ingress_rule.web[')]
    if len(planned) != 1:
        raise ValueError('Se esperaba exactamente una regla web para la IP solicitada.')

    def check_rule(values):
        if not values or values.get('security_group_id') != group or values.get('ip_protocol') != 'tcp' or \
                values.get('from_port') != 80 or values.get('to_port') != 80 or values.get('cidr_ipv4') != cidr:
            raise ValueError('La regla prevista no coincide con HTTP y la IP solicitada.')
    check_rule(planned[0]['values'])
    changes = 0
    for item in plan.get('resource_changes', []):
        actions = item['change']['actions']
        if actions == ['no-op'] or (item.get('mode') == 'data' and actions == ['read']):
            continue
        if not re.fullmatch(r'aws_vpc_security_group_ingress_rule\.web\["[0-9./]+"\]', item['address']):
            raise ValueError('El plan cambia otros recursos. No se aplico; revisar la salida de Terraform.')
        if any(action not in ('create', 'update', 'delete') for action in actions):
            raise ValueError('Accion de Terraform inesperada.')
        if 'create' in actions or 'update' in actions:
            check_rule(item['change'].get('after'))
        if 'delete' in actions:
            previous = item['change'].get('before', {})
            if previous.get('security_group_id') != group or previous.get('from_port') != 80 or previous.get('to_port') != 80:
                raise ValueError('La regla anterior no corresponde al acceso web propio.')
        changes += 1
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ip', help='IPv4 publica de tu computadora')
    parser.add_argument('--apply', action='store_true', help='Aplicar el plan despues de comprobar su alcance')
    args = parser.parse_args()
    cidr = public_cidr(args.ip)
    if sys.platform != 'linux':
        raise RuntimeError('Ejecuta este ayudante en la terminal del laboratorio.')
    state = ROOT / 'output/aws'
    session = state / 'session.tfvars.json'
    values = json.loads(session.read_text())
    caller = aws_read(values['region'], 'sts', 'get-caller-identity')
    if caller['Account'] != values['expected_account_id']:
        raise ValueError('La sesion de AWS no corresponde a la cuenta del estado.')
    values['web_cidrs'] = [cidr]
    parameters = state / 'web.tfvars.json'
    parameters.write_text(json.dumps(values, indent=2) + '\n')
    os.chmod(str(parameters), 0o600)
    terraform = ROOT / 'output/tools/terraform/terraform'
    base = [str(terraform), '-chdir=' + str(ROOT / 'infra/aws-lab')]
    plan = state / 'web.tfplan'
    subprocess.run(base + ['plan', '-input=false', '-no-color', '-var-file=' + str(parameters), '-out=' + str(plan)], check=True)
    output = subprocess.run(base + ['show', '-json', str(plan)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    count = validate_web_plan(json.loads(output.stdout), cidr)
    print('Plan verificado: solo reglas HTTP del servidor para ' + cidr + '.', flush=True)
    if not args.apply:
        print('Para aplicarlo, repeti el comando agregando --apply.', flush=True)
        return
    if count:
        subprocess.run(base + ['apply', '-input=false', '-no-color', str(plan)], check=True)
    session.write_text(json.dumps(values, indent=2) + '\n')
    os.chmod(str(session), 0o600)
    inventory = subprocess.run(base + ['output', '-json', 'inventory'], stdout=subprocess.PIPE, check=True)
    server = json.loads(inventory.stdout)['server']
    address = str(ipaddress.IPv4Address(server['public_ip']))
    print('Tienda HTTP autorizada desde tu IP: http://' + address + '/', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Error: ' + str(error), file=sys.stderr)
        sys.exit(1)
