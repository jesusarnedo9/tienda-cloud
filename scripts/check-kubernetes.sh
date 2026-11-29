#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if command -v cygpath >/dev/null 2>&1; then
    root=$(cygpath -m "$root")
    export MSYS_NO_PATHCONV=1
fi
cd "$root"
mkdir -p output/kubernetes
kubectl kustomize deploy/kubernetes/local > output/kubernetes/rendered.yaml
node scripts/check-kubernetes.cjs output/kubernetes/rendered.yaml
# Herramienta y esquemas fijados; no requiere conectarse a ningun cluster.
docker run --rm -i --entrypoint /kubeconform \
    ghcr.io/yannh/kubeconform:v0.8.0@sha256:faffaf43f95aa6425306e1ab8d6fcad72acb9049158f38e574c085ea1ec0f64e \
    -strict -summary -kubernetes-version 1.36.4 \
    -schema-location 'https://raw.githubusercontent.com/yannh/kubernetes-json-schema/5a69f8365c9d3ed7de997f5365e22481cf775fa2/{{.NormalizedKubernetesVersion}}-standalone{{.StrictSuffix}}/{{.ResourceKind}}{{.KindSuffix}}.json' \
    < output/kubernetes/rendered.yaml
