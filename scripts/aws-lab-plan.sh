#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$root"
key_pair=${1:-}
if [ -n "$key_pair" ] && [[ ! "$key_pair" =~ ^[A-Za-z0-9._-]{1,255}$ ]]; then
    printf 'Nombre de par de claves invalido.\n' >&2
    exit 2
fi
command -v aws >/dev/null || { printf 'Se necesita AWS CLI en esta terminal.\n' >&2; exit 2; }
export AWS_PAGER=''
configured_region=$(aws configure get region 2>/dev/null || true)
region=${AWS_REGION:-${AWS_DEFAULT_REGION:-${configured_region:-us-east-1}}}
account=$(aws sts get-caller-identity --region "$region" --query Account --output text)
[[ "$account" =~ ^[0-9]{12}$ ]] || { printf 'No se pudo verificar la cuenta de la sesion.\n' >&2; exit 1; }
# Cuando el laboratorio trae un solo par de claves, se selecciona automaticamente.
if [ -z "$key_pair" ]; then
    pairs=$(aws ec2 describe-key-pairs --region "$region" --query 'KeyPairs[].KeyName' --output json)
    key_pair=$(python3 - "$pairs" <<'PY'
import json,sys
names=json.loads(sys.argv[1])
if len(names) != 1:
    raise SystemExit('Indica un nombre al ejecutar el ayudante. Pares disponibles: '+', '.join(names))
print(names[0])
PY
)
fi
[[ "$key_pair" =~ ^[A-Za-z0-9._-]{1,255}$ ]] || { printf 'El nombre de la clave EC2 no es valido.\n' >&2; exit 2; }
printf 'Par de claves EC2 seleccionado: %s\n' "$key_pair"
# Solo consulta metadatos del par de claves: AWS no devuelve su clave privada.
aws ec2 describe-key-pairs --region "$region" --key-names "$key_pair" --query 'KeyPairs[0].KeyName' --output text >/dev/null
admin_ip=$(curl --fail --silent --show-error https://checkip.amazonaws.com)
python3 scripts/install_terraform.py
python3 - "$root" "$account" "$admin_ip" "$key_pair" "$region" <<'PY'
import ipaddress,json,sys
from pathlib import Path
root,account,address,key,region=sys.argv[1:]
address=str(ipaddress.IPv4Address(address.strip()))
out=Path(root)/'output/aws'
out.mkdir(parents=True,exist_ok=True)
values={'expected_account_id':account,'admin_cidrs':[address+'/32'],'existing_key_pair_name':key,'region':region}
previous=out/'session.tfvars.json'
if previous.exists():
    saved=json.loads(previous.read_text())
    if saved.get('expected_account_id')==account:
        values['web_cidrs']=saved.get('web_cidrs',[])
(out/'session.tfvars.json').write_text(json.dumps(values,indent=2)+'\n',encoding='utf-8')
(out/'state'/account).mkdir(parents=True,exist_ok=True)
print('Parametros locales preparados para la cuenta y la IP de salida de esta terminal.')
PY
terraform="$root/output/tools/terraform/terraform"
[ -f "$terraform" ] || { printf 'Este ayudante se ejecuta en la terminal Linux del laboratorio.\n' >&2; exit 2; }
"$terraform" -chdir=infra/aws-lab init -input=false -reconfigure -lockfile=readonly \
    -backend-config="path=$root/output/aws/state/$account/terraform.tfstate"
"$terraform" -chdir=infra/aws-lab plan -input=false \
    -var-file="$root/output/aws/session.tfvars.json" -out="$root/output/aws/plan.tfplan"
printf '\nPlan preparado en output/aws/plan.tfplan. Todavia no se crearon recursos.\n'
