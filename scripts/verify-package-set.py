#!/usr/bin/python3
"""Verifica conjuntos aprovados de pacotes (artefatos locais e estado instalado).

Uso:
  scripts/verify-package-set.py --manifest CAMINHO [--set NOME] [--installed]
  scripts/verify-package-set.py --manifest CAMINHO --installed --components

Sem ``--installed`` valida todos os artefatos do manifesto (hash e metadados).
Com ``--installed`` valida pacotes de componente instalados contra um conjunto
aprovado e confere integridade/origem local. Nada é alterado.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from advbr_websigner.package_sets import (  # noqa: E402
    COMPONENT_PACKAGES,
    PackageSetError,
    load_manifest,
    match_installed,
    verify_all_artifacts,
    verify_artifact,
    verify_installed,
)


def _installed_components() -> dict[str, str]:
    result = subprocess.run(
        ["pacman", "-Q"], capture_output=True, text=True, check=False,
        env={"LC_ALL": "C", "PATH": "/usr/bin"},
    )
    if result.returncode != 0:
        raise PackageSetError("pacman -Q falhou")
    found: dict[str, str] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in COMPONENT_PACKAGES:
            found[parts[0]] = parts[1]
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--set", dest="set_name")
    parser.add_argument("--installed", action="store_true")
    options = parser.parse_args()
    try:
        manifest = load_manifest(options.manifest)
        if not options.installed:
            if options.set_name:
                release = manifest[options.set_name]
                result = {
                    str(spec.artifact): verify_artifact(spec)
                    for spec in release.packages.values()
                }
            else:
                result = verify_all_artifacts(manifest)
            print(json.dumps({"ok": True, "artefatos": len(result)}, ensure_ascii=False))
            return 0
        installed = _installed_components()
        release = match_installed(manifest, installed, require_host=True)
        if options.set_name and release.name != options.set_name:
            raise PackageSetError(
                f"conjunto instalado corresponde a {release.name}, não {options.set_name}"
            )
        for name, version in sorted(installed.items()):
            spec = release.packages[name]
            if spec.version != version:
                raise PackageSetError(f"{name}: versão divergente")
            verify_artifact(spec)
            verify_installed(spec, verify_artifact(spec))
        print(json.dumps({
            "ok": True,
            "conjunto": release.name,
            "instalados": installed,
        }, ensure_ascii=False))
        return 0
    except PackageSetError as error:
        print(json.dumps({"ok": False, "erro": str(error)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
