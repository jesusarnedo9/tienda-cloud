#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
cd "$root"
mkdir -p output/kubernetes
for overlay in local aws-lab gitops; do
    rendered="output/kubernetes/rendered-$overlay.yaml"
    printf '\nOverlay: %s\n' "$overlay"
    kubectl kustomize "deploy/kubernetes/$overlay" > "$rendered"
    mode=""
    if [ "$overlay" = gitops ]; then mode=gitops; fi
    node scripts/check-kubernetes.cjs "$rendered" "$mode"
    # Herramienta y esquemas fijados; no requiere conectarse a ningun cluster.
    docker run --rm -i --entrypoint /kubeconform \
        ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e \
        -strict -summary -kubernetes-version 1.36.4 \
        -schema-location 'https://raw.githubusercontent.com/yannh/kubernetes-json-schema/5a69f8365c9d3ed7de997f5365e22481cf775fa2/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}.json' \
        < "$rendered"
done

for resource in application project; do
    printf '\nArgo CD: %s\n' "$resource"
    docker run --rm -i --entrypoint /kubeconform \
        --mount "type=bind,source=$root/deploy/gitops/schemas,target=/schemas,readonly" \
        ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e \
        -strict -summary -schema-location "/schemas/$resource.schema.json" < "deploy/gitops/$resource.json"
done
docker run --rm -i --entrypoint /kubeconform \
    ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e \
    -strict -summary -kubernetes-version 1.36.4 \
    -schema-location 'https://raw.githubusercontent.com/yannh/kubernetes-json-schema/5a69f8365c9d3ed7de997f5365e22481cf775fa2/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}.json' \
    < deploy/gitops/permissions.json
