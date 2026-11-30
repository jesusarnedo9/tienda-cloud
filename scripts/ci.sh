#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# Git Bash usa rutas /c/...; Docker Desktop recibe la ruta nativa de Windows.
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
cd "$root"

# Este proceso usa datos ficticios propios, incluso si existe un .env local.
export POSTGRES_PASSWORD=ci_admin
export CATALOG_DB_PASSWORD=ci_catalog
export ORDERS_DB_PASSWORD=ci_orders

compose_files=(-f "$root/compose.yaml" -f "$root/compose.e2e.yaml" --env-file "$root/.env.example")

check() {
    docker compose version
    for source in db/init/*.sh db/migrations/*.sh scripts/*.sh; do
        bash -n "$source"
    done
    for source in web/src/*.js web/tests/*.cjs scripts/*.cjs scripts/tests/*.cjs; do
        node --check "$source"
    done
    node --test scripts/tests/images.test.cjs
    docker compose "${compose_files[@]}" config --quiet
    for source in services/catalog/Dockerfile services/orders/Dockerfile web/Dockerfile; do
        printf '\nHadolint: %s\n' "$source"
        docker run --rm -i --entrypoint hadolint ghcr.io/hadolint/hadolint:v2.15.1-debian@sha256:9a3944b7fddcb947d1ffd90829ac1a6e5c30479223358f249d8b96c7d0019e27 \
            --failure-threshold warning - < "$source"
    done
    for source in db/init/*.sh db/migrations/*.sh scripts/*.sh; do
        printf '\nShellCheck: %s\n' "$source"
        docker run --rm -i --entrypoint shellcheck koalaman/shellcheck-alpine:v0.11.0@sha256:9955be09ea7f0dbf7ae942ac1f2094355bb30d96fffba0ec09f5432207544002 \
            --severity=warning --shell=bash - < "$source"
    done
    printf '\nActionlint: .github/workflows/ci.yml\n'
    docker run --rm -i --entrypoint actionlint rhysd/actionlint:1.7.7@sha256:887a259a5a534f3c4f36cb02dca341673c6089431057242cdc931e9f133147e9 - < .github/workflows/ci.yml
    printf '\nKubernetes: manifiestos y referencias de imagenes\n'
    bash scripts/check-kubernetes.sh
    printf '\nMonitoreo: chart, imagenes y servicios internos\n'
    bash scripts/check-monitoring.sh
    printf '\nAWS: identidad SSH, arranque y despliegue\n'
    bash scripts/check-bootstrap.sh
    printf '\nTerraform: validacion y planes simulados\n'
    bash scripts/check-terraform.sh
}

project_name=""
report_dir=""
test_containers=()

compose() {
    docker compose --project-directory "$root" -p "$project_name" "${compose_files[@]}" "$@"
}

cleanup() {
    local status=$?
    trap - EXIT
    set +e
    compose logs --no-color > "$report_dir/services.log" 2>&1
    compose ps --all > "$report_dir/containers.txt" 2>&1
    for container in "${test_containers[@]}"; do
        docker rm -f "$container" >/dev/null 2>&1
    done
    compose --profile test down --volumes --remove-orphans
    local cleanup_status=$?
    local remaining_containers remaining_volumes remaining_networks
    remaining_containers=$(docker ps -aq --filter "label=com.docker.compose.project=$project_name") || cleanup_status=1
    remaining_volumes=$(docker volume ls -q --filter "label=com.docker.compose.project=$project_name") || cleanup_status=1
    remaining_networks=$(docker network ls -q --filter "label=com.docker.compose.project=$project_name") || cleanup_status=1
    if [ -n "$remaining_containers$remaining_volumes$remaining_networks" ]; then
        cleanup_status=1
    fi
    if [ "$cleanup_status" -ne 0 ]; then
        printf 'No se pudieron retirar todos los recursos de %s\n' "$project_name" >&2
        if [ "$status" -eq 0 ]; then status=$cleanup_status; fi
    fi
    {
        printf '# Resultados de CI\n\n'
        printf '| Grupo | Codigo de salida |\n| --- | --- |\n'
        if [ -f "$report_dir/results.tsv" ]; then
            while IFS=$'\t' read -r label result; do
                printf '| %s | %s |\n' "$label" "$result"
            done < "$report_dir/results.tsv"
        fi
        printf '\nResultado del proceso: **%s** (0 indica exito).\n' "$status"
        printf '\nLos archivos XML contienen los detalles de cada prueba.\n'
    } > "$report_dir/summary.md"
    exit "$status"
}

run_tests() {
    local label=$1 service=$2
    shift 2
    local container="${project_name}-${label}"
    local result=0
    test_containers+=("$container")
    printf '\n=== %s ===\n' "$label"
    compose --profile test run --no-deps --name "$container" "$service" "$@" || result=$?
    if ! docker cp "$container:/tmp/test-results.xml" "$report_dir/$label.xml"; then
        printf 'Falta el reporte XML de %s\n' "$label" >&2
        if [ "$result" -eq 0 ]; then result=1; fi
    fi
    printf '%s\t%s\n' "$label" "$result" >> "$report_dir/results.tsv"
    docker rm -f "$container" >/dev/null 2>&1 || true
    return "$result"
}

test_application() {
    project_name=${COMPOSE_PROJECT_NAME:-"tienda-cloud-ci-$(date +%s)-$$"}
    if [[ ! "$project_name" =~ ^tienda-cloud-ci-[a-z0-9][a-z0-9-]*$ ]]; then
        printf 'Usa un nombre exclusivo de pruebas con prefijo tienda-cloud-ci-.\n' >&2
        return 2
    fi
    local existing_containers existing_volumes existing_networks
    existing_containers=$(docker ps -aq --filter "label=com.docker.compose.project=$project_name")
    existing_volumes=$(docker volume ls -q --filter "label=com.docker.compose.project=$project_name")
    existing_networks=$(docker network ls -q --filter "label=com.docker.compose.project=$project_name")
    if [ -n "$existing_containers$existing_volumes$existing_networks" ]; then
        printf 'El nombre %s ya tiene recursos. No se van a reutilizar ni borrar.\n' "$project_name" >&2
        return 2
    fi
    export CATALOG_IMAGE="$project_name-catalog:ci"
    export ORDERS_IMAGE="$project_name-orders:ci"
    export WEB_IMAGE="$project_name-web:ci"
    export CATALOG_TEST_IMAGE="$project_name-catalog-tests:ci"
    export ORDERS_TEST_IMAGE="$project_name-orders-tests:ci"
    export WEB_TEST_IMAGE="$project_name-web-tests:ci"
    export SOURCE_COMMIT="${SOURCE_COMMIT:-$(git rev-parse HEAD)}"
    export SOURCE_URL="${SOURCE_URL:-https://github.com/jesusarnedo9/tienda-cloud}"
    report_dir="$root/output/ci/$project_name"
    mkdir -p "$report_dir"
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    compose config --quiet
    compose pull db migrate
    compose build --pull catalog orders web
    compose up --no-build -d --wait --wait-timeout 150 web
    compose --profile test up -d --wait --wait-timeout 90 test-db
    compose --profile test run --no-deps --rm test-migrate
    compose --profile test build tests orders-tests web-tests

    local failures=0
    run_tests catalog tests python -m pytest -q -p no:cacheprovider --junitxml=/tmp/test-results.xml tests || failures=$((failures + 1))
    run_tests orders orders-tests python -m pytest -q -p no:cacheprovider --junitxml=/tmp/test-results.xml tests || failures=$((failures + 1))
    run_tests web web-tests node --test --test-reporter=spec --test-reporter-destination=stdout \
        --test-reporter=junit --test-reporter-destination=/tmp/test-results.xml \
        tests/catalog.dom.cjs tests/cart.dom.cjs || failures=$((failures + 1))
    run_tests checkout web-tests node --test --test-reporter=spec --test-reporter-destination=stdout \
        --test-reporter=junit --test-reporter-destination=/tmp/test-results.xml \
        tests/checkout.http.cjs || failures=$((failures + 1))
    if [ "$failures" -ne 0 ]; then
        printf '\nFallaron %s grupos de pruebas.\n' "$failures" >&2
        return 1
    fi
    if [ "${EXPORT_RUNTIME_IMAGES:-0}" = 1 ]; then
        bash scripts/export-images.sh "$project_name" "$SOURCE_COMMIT" "$SOURCE_URL"
    fi
    printf '\nTodos los grupos de pruebas pasaron.\n'
}

case "${1:-}" in
    check) check ;;
    test) test_application ;;
    *) printf 'Uso: bash scripts/ci.sh {check|test}\n' >&2; exit 2 ;;
esac
