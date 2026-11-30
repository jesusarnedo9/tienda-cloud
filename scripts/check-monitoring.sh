#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
mkdir -p "$root/output/monitoring-check"
image='python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7'
# Solo archivos publicos y una salida dedicada; sin estado, credenciales o claves.
docker run --rm --read-only --tmpfs /tmp --env PYTHONDONTWRITEBYTECODE=1 \
    --env HELM_CACHE_HOME=/tmp/helm/cache --env HELM_CONFIG_HOME=/tmp/helm/config --env HELM_DATA_HOME=/tmp/helm/data \
    --mount "type=bind,source=$root/scripts,target=/work/scripts,readonly" \
    --mount "type=bind,source=$root/deploy/monitoring,target=/work/deploy/monitoring,readonly" \
    --mount "type=bind,source=$root/infra/tools.lock.json,target=/work/infra/tools.lock.json,readonly" \
    --mount "type=bind,source=$root/output/monitoring-check,target=/work/output" --workdir /work \
    "$image" python scripts/check_monitoring.py
