#!/usr/bin/env python3
"""Instala Helm verificado dentro de output/tools, sin cambiar el sistema."""
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    spec = json.loads((ROOT / 'infra/tools.lock.json').read_text())['helm']
    system = platform.system().lower()
    if system not in ('linux', 'windows') or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise RuntimeError('Este instalador admite Windows o Linux x64.')
    package = spec['packages'][system + '_amd64']
    directory = ROOT / 'output/tools/helm'
    directory.mkdir(parents=True, exist_ok=True)
    extension = '.zip' if system == 'windows' else '.tar.gz'
    archive = directory / ('helm-' + spec['version'] + extension)
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != package['sha256']:
        with urllib.request.urlopen(package['url'], timeout=60) as response:
            archive.write_bytes(response.read())
    data = archive.read_bytes()
    if hashlib.sha256(data).hexdigest() != package['sha256']:
        raise RuntimeError('SHA256 de Helm no valido.')
    binary = 'helm.exe' if system == 'windows' else 'helm'
    member = system + '-amd64/' + binary
    if system == 'windows':
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            payload = source.read(member)
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as source:
            payload = source.extractfile(member).read()
    destination = directory / binary
    destination.write_bytes(payload)
    if system == 'linux':
        os.chmod(str(destination), 0o755)
    print('Helm ' + spec['version'] + ' verificado en output/tools/helm.')


if __name__ == '__main__':
    main()
