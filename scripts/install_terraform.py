#!/usr/bin/env python3
"""Descarga Terraform verificado en output/tools, sin instalarlo globalmente."""
import hashlib
import json
import os
import platform
from pathlib import Path
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent

def main():
    spec = json.loads((ROOT / "infra/tools.lock.json").read_text(encoding="utf-8"))["terraform"]
    machine = platform.machine().lower()
    if machine not in ("x86_64", "amd64"):
        raise SystemExit("Este instalador del laboratorio admite Windows/Linux x64.")
    system = platform.system().lower()
    if system not in ("windows", "linux"):
        raise SystemExit("Usa los binarios oficiales para tu sistema.")
    package = spec["packages"][system + "_amd64"]
    directory = ROOT / "output/tools/terraform"
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / ("terraform_" + spec["version"] + "_" + system + "_amd64.zip")
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != package["sha256"]:
        urllib.request.urlretrieve(package["url"], str(archive))
    if hashlib.sha256(archive.read_bytes()).hexdigest() != package["sha256"]:
        raise SystemExit("No coincide el SHA256 del paquete de Terraform.")
    filename = "terraform.exe" if system == "windows" else "terraform"
    destination = directory / filename
    # Solo se extrae el ejecutable esperado, sin usar rutas del archivo ZIP.
    with zipfile.ZipFile(str(archive)) as source:
        destination.write_bytes(source.read(filename))
    if system == "linux":
        os.chmod(str(destination), 0o755)
    print("Terraform " + spec["version"] + " verificado: " + str(destination))

if __name__ == "__main__":
    main()
