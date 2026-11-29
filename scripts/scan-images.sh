#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
cd "$root"

commit=${SOURCE_COMMIT:-$(git rev-parse HEAD)}
source_url=${SOURCE_URL:-https://github.com/jesusarnedo9/tienda-cloud}
images="$root/output/images"
reports="$root/output/security"
scanner='aquasec/trivy:0.76.2@sha256:8f6bb947dbc528902e11f2f5be52f7b519f6a39d5d148f41166f2040499768fb'
cache='tienda-cloud-trivy-cache'
mkdir -p "$reports"
node scripts/images.cjs verify "$images" "$commit" "$source_url"
# La cache contiene la base publica de vulnerabilidades, no datos de la tienda.
docker volume create --label tienda-cloud.cache=trivy "$cache" >/dev/null
# La lectura del archivo comprimido es mas rapida desde el disco de Docker que desde Windows.
input_volume="tienda-cloud-trivy-input-$(date +%s)-$$"
scanner_container="$input_volume-scan"
docker volume create --label tienda-cloud.temporary=trivy-input "$input_volume" >/dev/null
cleanup_input() {
    local status=$?
    trap - EXIT
    docker rm -f "$scanner_container" >/dev/null 2>&1 || true
    if ! docker volume rm "$input_volume" >/dev/null; then
        printf 'No se pudo retirar el volumen temporal del escaneo.\n' >&2
        if [ "$status" -eq 0 ]; then status=1; fi
    fi
    exit "$status"
}
trap cleanup_input EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
docker run --rm --entrypoint sh --mount "type=bind,source=$images,target=/source,readonly" \
    --mount "type=volume,source=$input_volume,target=/images" "$scanner" -c 'cp /source/*.tar.gz /images/'
node -e 'const m=require(process.argv[1]);for(const i of m.images)console.log(i.archive_sha256+"  /images/"+i.archive)' \
    "$images/images.json" > "$reports/archive-checksums.txt"
docker run --rm -i --entrypoint sh --mount "type=volume,source=$input_volume,target=/images,readonly" \
    "$scanner" -c 'sha256sum -c -' < "$reports/archive-checksums.txt"

for service in catalog orders web postgres; do
    printf '\nEscaneando %s\n' "$service"
    docker run --rm --name "$scanner_container" --mount "type=volume,source=$input_volume,target=/images,readonly" \
        --mount "type=bind,source=$reports,target=/reports" \
        --mount "type=volume,source=$cache,target=/cache" "$scanner" image \
        --cache-dir /cache --no-progress --timeout 10m --scanners vuln --list-all-pkgs \
        --format json --output "/reports/$service.json" --exit-code 0 \
        --input "/images/$service.tar.gz"
    docker run --rm --mount "type=bind,source=$reports,target=/reports" "$scanner" convert \
        --format cyclonedx --output "/reports/$service.cdx.json" "/reports/$service.json"
done
# El exit-code 0 de Trivy solo permite reunir todos los reportes; esta decision bloquea.
node scripts/images.cjs gate "$images" "$reports" "$commit" "$source_url"
