#!/usr/bin/env python3
"""Renderiza el chart fijado y verifica imagenes, servicios y ausencia de credenciales."""
import json
from pathlib import Path
import re
import subprocess

import install_helm
from remote.aws_monitoring_node import PUBLIC_FILES, download, validate_configuration

ROOT = Path(__file__).resolve().parents[1]


def main():
    tools = json.loads((ROOT / 'infra/tools.lock.json').read_text())
    files = {name: (ROOT / name).read_text() for name in PUBLIC_FILES}
    validate_configuration(tools['helm'], tools['monitoring'], files)
    install_helm.main()
    chart = ROOT / 'output/monitoring-chart.tgz'
    download({'url': tools['monitoring']['chart_url'], 'sha256': tools['monitoring']['chart_sha256']}, chart)
    helm = ROOT / 'output/tools/helm/helm'
    values = ROOT / 'deploy/monitoring/values.json'
    subprocess.run([str(helm), 'lint', str(chart), '--values', str(values)], check=True)
    rendered = subprocess.run([str(helm), 'template', 'monitoring', str(chart), '--namespace', 'monitoring',
                               '--kube-version', '1.36.6', '--values', str(values), '--include-crds'],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout.decode()
    (ROOT / 'output/rendered.yaml').write_text(rendered)
    images = {match.group(1) for match in re.finditer(r'^\s*image:\s*["\']?([^\s"\'\n]+)', rendered, re.M)
              if '/' in match.group(1) and ':' in match.group(1)}
    expected = set(tools['monitoring']['images'])
    for image in images:
        if not re.fullmatch(r'.+@sha256:[a-f0-9]{64}', image):
            raise ValueError('El chart renderizo una imagen sin digest valido.')
        before, digest = image.split('@')
        canonical = before.rsplit(':', 1)[0] + '@' + digest
        if canonical not in expected:
            raise ValueError('El chart renderizo una imagen fuera del lock.')
    if len(images) != 6:
        raise ValueError('No se renderizaron las seis imagenes principales esperadas.')
    reloader = next(image for image in expected if '/prometheus-config-reloader@' in image)
    reloader_digest = reloader.split('@')[1]
    if reloader_digest not in rendered:
        raise ValueError('Falta el digest del config-reloader en la configuracion del operador.')
    if re.search(r'^kind: Secret$', rendered, re.M) or re.search(r'^  type: (NodePort|LoadBalancer)$', rendered, re.M):
        raise ValueError('El chart incluyo credenciales o servicios publicos fuera del alcance.')
    print('Monitoreo: chart valido, siete imagenes fijadas, sin Secrets renderizados ni servicios publicos.')


if __name__ == '__main__':
    main()
