#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
cd "$root"
data="$root/output/terraform-check"
mkdir -p "$data"
image='hashicorp/terraform:1.17.2@sha256:6e9c1e647c31a960dc9b59e13272f9111d90010c10b717f77ffb324767660475'
run_terraform() {
    docker run --rm --mount "type=bind,source=$root/infra/aws-lab,target=/infra,readonly" \
        --mount "type=bind,source=$data,target=/data" --env TF_DATA_DIR=/data \
        --env AWS_EC2_METADATA_DISABLED=true "$image" -chdir=/infra "$@"
}
run_terraform fmt -check -recursive
run_terraform init -backend=false -lockfile=readonly -input=false -no-color
run_terraform validate -no-color
# mock_provider sustituye las llamadas a AWS; no se aplican recursos reales.
run_terraform test -no-color
