#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
cd "$root"

project_name=${1:?Falta el proyecto de CI}
commit=${2:?Falta el commit}
source_url=${3:?Falta el repositorio de origen}
[[ "$project_name" =~ ^tienda-cloud-ci-[a-z0-9][a-z0-9-]*$ ]] || { printf 'Proyecto de CI invalido.\n' >&2; exit 2; }
[[ "$commit" =~ ^[a-f0-9]{40}$ ]] || { printf 'Commit invalido.\n' >&2; exit 2; }
output="$root/output/images"
mkdir -p "$output"

for service in catalog orders web postgres; do
    compose_service=$service
    if [ "$service" = postgres ]; then compose_service=db; fi
    container=$(docker ps -q --filter "label=com.docker.compose.project=$project_name" --filter "label=com.docker.compose.service=$compose_service")
    [ -n "$container" ] && [[ "$container" != *$'\n'* ]] || { printf 'No hay una instancia activa de %s.\n' "$compose_service" >&2; exit 1; }
    reference=$(docker inspect --format '{{.Config.Image}}' "$container")
    if [ "$service" != postgres ]; then
        [ "$reference" = "$project_name-$service:ci" ] || { printf 'Referencia inesperada de %s.\n' "$service" >&2; exit 1; }
    else
        [ "$reference" = postgres:17-alpine ] || { printf 'Referencia inesperada de PostgreSQL.\n' >&2; exit 1; }
    fi
    tested_id=$(docker inspect --format '{{.Image}}' "$container")
    tagged_id=$(docker image inspect --format '{{.Id}}' "$reference")
    [ "$tested_id" = "$tagged_id" ] || { printf 'La etiqueta de %s cambio despues de probarla.\n' "$service" >&2; exit 1; }
    docker image inspect "$reference" > "$output/$service.inspect.json"
    printf '%s\n' "$reference" > "$output/$service.reference.txt"
    printf 'Exportando la imagen probada: %s\n' "$service"
    docker image save "$reference" | gzip -n -1 > "$output/$service.tar.gz.tmp"
    mv "$output/$service.tar.gz.tmp" "$output/$service.tar.gz"
    if [ "$service" = postgres ]; then
        migration=$(docker ps -aq --filter "label=com.docker.compose.project=$project_name" --filter 'label=com.docker.compose.service=migrate')
        [ -n "$migration" ] || { printf 'Falta el job de migracion.\n' >&2; exit 1; }
        migration_id=$(docker inspect --format '{{.Image}}' "$migration")
        [ "$migration_id" = "$tested_id" ] || { printf 'La migracion y PostgreSQL no usaron la misma imagen.\n' >&2; exit 1; }
    fi
done
node scripts/images.cjs create "$output" "$commit" "$source_url"
