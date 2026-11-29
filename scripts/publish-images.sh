#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
cd "$root"

mode=${1:-publish}
[ "$mode" = publish ] || [ "$mode" = dry-run ] || { printf 'Uso: publish-images.sh [publish|dry-run]\n' >&2; exit 2; }
if [ "$mode" = publish ]; then
    [ "${GITHUB_ACTIONS:-}" = true ] && [ "${GITHUB_REF:-}" = refs/heads/main ] && \
        { [ "${GITHUB_EVENT_NAME:-}" = push ] || [ "${GITHUB_EVENT_NAME:-}" = workflow_dispatch ]; } || { printf 'Solo se publica desde el workflow de main.\n' >&2; exit 2; }
fi
repository=${GITHUB_REPOSITORY:-jesusarnedo9/tienda-cloud}
[[ "$repository" =~ ^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$ ]] || { printf 'Repositorio invalido.\n' >&2; exit 2; }
commit=${SOURCE_COMMIT:-$(git rev-parse HEAD)}
source_url="https://github.com/$repository"
run_id=${GITHUB_RUN_ID:-0}
attempt=${GITHUB_RUN_ATTEMPT:-0}
[[ "$run_id" =~ ^[0-9]+$ ]] && [[ "$attempt" =~ ^[0-9]+$ ]] || { printf 'Ejecucion invalida.\n' >&2; exit 2; }
images="$root/output/images"
reports="$root/output/security"
output="$root/output/release"
mkdir -p "$output/digests"
node scripts/images.cjs gate "$images" "$reports" "$commit" "$source_url"
repository_lower=$(printf '%s' "$repository" | tr '[:upper:]' '[:lower:]')

for service in catalog orders web; do
    docker image load --input "$images/$service.tar.gz"
    local_reference=$(node -e 'const m=require(process.argv[1]);console.log(m.images.find(i=>i.service===process.argv[2]).local_reference)' "$images/images.json" "$service")
    docker image inspect "$local_reference" > "$output/$service.loaded.json"
    node scripts/images.cjs loaded "$images" "$service" "$output/$service.loaded.json" "$commit" "$source_url"
    reference="ghcr.io/$repository_lower-$service:sha-$commit-run-$run_id-$attempt"
    if [ "$mode" = dry-run ]; then
        printf 'Verificado para publicar, sin enviar al registry: %s\n' "$reference"
    else
        docker image tag "$local_reference" "$reference"
        docker image push "$reference"
        docker image inspect "$reference" --format '{{json .RepoDigests}}' > "$output/digests/$service.json"
    fi
done
if [ "$mode" = publish ]; then
    node scripts/images.cjs release "$images" "$reports" "$output/digests" "$repository" "$run_id" "$attempt" "$output"
fi
