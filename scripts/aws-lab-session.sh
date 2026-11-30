#!/usr/bin/env bash
# Cargar con source para que Terraform herede las credenciales de esta terminal.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    printf 'Usa: source scripts/aws-lab-session.sh [region]\n' >&2
    exit 2
fi

tienda_cloud_connect() {
    local region=${1:-us-east-1}
    local access_key secret_key session_token
    # Evita mostrar valores si esta terminal tenia xtrace habilitado.
    set +x
    IFS= read -r -s -p 'Access Key ID (solo el valor): ' access_key || return
    printf '\n'
    IFS= read -r -s -p 'Secret Access Key (solo el valor): ' secret_key || return
    printf '\n'
    IFS= read -r -s -p 'Session Token (solo el valor): ' session_token || return
    printf '\n'
    if [ -z "$access_key" ] || [ -z "$secret_key" ] || [ -z "$session_token" ]; then
        printf 'Falta alguno de los tres valores. No se cambio la sesion.\n' >&2
        return 2
    fi
    export AWS_ACCESS_KEY_ID="$access_key" AWS_SECRET_ACCESS_KEY="$secret_key" AWS_SESSION_TOKEN="$session_token"
    export AWS_DEFAULT_REGION="$region" AWS_PAGER=''
    unset AWS_PROFILE AWS_DEFAULT_PROFILE
    unset access_key secret_key session_token
    aws sts get-caller-identity
}

tienda_cloud_connect "${1:-us-east-1}"
