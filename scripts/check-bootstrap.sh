#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
# Solo codigo y configuracion publica; sin credenciales, estado, claves ni .env.
image='python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7'
docker run --rm --network none --read-only --tmpfs /tmp --env PYTHONDONTWRITEBYTECODE=1 \
    --mount "type=bind,source=$root/scripts,target=/work/scripts,readonly" \
    --mount "type=bind,source=$root/deploy/gitops,target=/work/deploy/gitops,readonly" \
    --mount "type=bind,source=$root/deploy/monitoring,target=/work/deploy/monitoring,readonly" \
    --mount "type=bind,source=$root/deploy/tls,target=/work/deploy/tls,readonly" \
    --mount "type=bind,source=$root/infra/tools.lock.json,target=/work/infra/tools.lock.json,readonly" --workdir /work \
    "$image" python -m unittest discover -s scripts/tests -p 'test_aws*.py' -v
