"""Conjuntos aprovados de pacotes para transição e reversão (2.1.0).

O roteiro de homologação da RC2 comparava versões fixas. Quando o SafeSign
passou de ``20261203-2`` para ``20261203-3`` para entregar o SONAME
``libaetpkss.so.3``, a reversão passou a recusar o conjunto atualizado.

Aqui os conjuntos aprovados são **dados explícitos** num manifesto JSON
versionado no artefato de distribuição local (fora do Git quando contém hashes
de pacotes proprietários). O código valida:

* o manifesto e seus campos (sem aceitar nomes de pacote ou versões arbitrárias);
* o hash de cada artefato local e seus metadados ``.PKGINFO`` via ``pacman -Qip``;
* que o conjunto instalado corresponde integralmente a um dos conjuntos
  aprovados — inclusive subconjuntos durante uma instalação interrompida — e
  nunca a uma mistura de revisões;
* integridade dos arquivos instalados (``pacman -Qkk``) e correspondência de
  metadados entre o pacote instalado e o artefato local aprovado.

Nada aqui executa ``pacman -U``, altera arquivos ou lê dados pessoais.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence

#: Nomes de pacotes conhecidos deste projeto. Manifesto não inventa nomes.
KNOWN_PACKAGES = (
    "advbr-websigner",
    "advbr-safesign",
    "advbr-softplan",
    "advbr-certisign",
    "advbr-native",
)

#: Pacotes de componente (tudo menos o hospedeiro).
COMPONENT_PACKAGES = KNOWN_PACKAGES[1:]

#: Campos comparados entre ``pacman -Qip`` (artefato) e ``pacman -Qi`` (instalado).
METADATA_FIELDS = ("Name", "Version", "Architecture", "Packager", "Build Date")

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class PackageSetError(ValueError):
    """Manifesto inválido ou conjunto não aprovado."""


@dataclass(frozen=True)
class PackageSpec:
    name: str
    version: str
    arch: str
    artifact: Path
    relative_artifact: str
    sha256: str

    def as_dict(self) -> Dict[str, str]:
        return {
            "name": self.name,
            "version": self.version,
            "arch": self.arch,
            "artifact": self.relative_artifact,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class ReleaseSet:
    name: str
    packages: Mapping[str, PackageSpec]
    description: str = ""

    @property
    def host(self) -> Optional[PackageSpec]:
        return self.packages.get("advbr-websigner")

    @property
    def components(self) -> Mapping[str, PackageSpec]:
        return {
            name: spec for name, spec in self.packages.items()
            if name in COMPONENT_PACKAGES
        }


@dataclass(frozen=True)
class ApprovedManifest:
    path: Path
    schema: int
    sets: Mapping[str, ReleaseSet]
    rollback_host: PackageSpec

    def __getitem__(self, name: str) -> ReleaseSet:
        try:
            return self.sets[name]
        except KeyError as error:
            raise PackageSetError(f"conjunto não aprovado: {name}") from error


def _safe_relative(base: Path, relative: object, field: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise PackageSetError(f"{field}: caminho relativo ausente")
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise PackageSetError(f"{field}: caminho relativo inválido: {relative}")
    resolved = (base / candidate).resolve()
    try:
        resolved.relative_to(base.resolve())
    except ValueError as error:
        raise PackageSetError(f"{field}: caminho fora do manifesto: {relative}") from error
    return resolved


def _parse_package(payload: object, base: Path, source: str) -> PackageSpec:
    if not isinstance(payload, dict):
        raise PackageSetError(f"{source}: pacote precisa ser objeto")
    name = payload.get("name")
    version = payload.get("version")
    arch = payload.get("arch")
    relative = payload.get("artifact")
    digest = payload.get("sha256")
    if name not in KNOWN_PACKAGES:
        raise PackageSetError(f"{source}: pacote desconhecido: {name!r}")
    if not isinstance(version, str) or not version.strip():
        raise PackageSetError(f"{source}/{name}: versão ausente")
    if not isinstance(arch, str) or arch not in ("any", "x86_64"):
        raise PackageSetError(f"{source}/{name}: arquitetura inválida")
    if not isinstance(digest, str) or not _SHA256_RE.match(digest):
        raise PackageSetError(f"{source}/{name}: sha256 inválido")
    artifact = _safe_relative(base, relative, f"{source}/{name}/artifact")
    return PackageSpec(
        name=name,
        version=version.strip(),
        arch=arch,
        artifact=artifact,
        relative_artifact=str(relative),
        sha256=digest,
    )


def _expand_set(
    name: str,
    raw: object,
    base: Path,
    sets: Mapping[str, ReleaseSet],
) -> ReleaseSet:
    if not isinstance(raw, dict):
        raise PackageSetError(f"conjunto {name}: precisa ser objeto")
    description = raw.get("description", "")
    if not isinstance(description, str):
        raise PackageSetError(f"conjunto {name}: descrição inválida")
    if "base" in raw:
        base_name = raw["base"]
        if not isinstance(base_name, str):
            raise PackageSetError(f"conjunto {name}: base inválida")
        if base_name not in sets:
            raise PackageSetError(f"conjunto {name}: base desconhecida: {base_name}")
        packages: Dict[str, PackageSpec] = dict(sets[base_name].packages)
        replace = raw.get("replace", {})
        if not isinstance(replace, dict) or not replace:
            raise PackageSetError(f"conjunto {name}: 'replace' ausente ou vazio")
        for pkg_name, pkg_payload in replace.items():
            if pkg_name not in packages:
                raise PackageSetError(f"conjunto {name}: substitui pacote ausente: {pkg_name}")
            spec = _parse_package(pkg_payload, base, f"{name}/{pkg_name}")
            if spec.name != pkg_name:
                raise PackageSetError(f"conjunto {name}: nome divergente em replace")
            packages[pkg_name] = spec
    else:
        payload = raw.get("packages")
        if not isinstance(payload, dict) or not payload:
            raise PackageSetError(f"conjunto {name}: 'packages' ausente ou vazio")
        packages = {}
        for pkg_name, pkg_payload in payload.items():
            if pkg_name not in KNOWN_PACKAGES:
                raise PackageSetError(f"conjunto {name}: pacote desconhecido: {pkg_name!r}")
            spec = _parse_package(pkg_payload, base, f"{name}/{pkg_name}")
            if spec.name != pkg_name:
                raise PackageSetError(f"conjunto {name}: nome divergente em packages")
            packages[pkg_name] = spec
    if "advbr-websigner" not in packages:
        raise PackageSetError(f"conjunto {name}: hospedeiro advbr-websigner ausente")
    return ReleaseSet(name=name, packages=packages, description=description)


def load_manifest(path: os.PathLike | str) -> ApprovedManifest:
    """Lê e valida o manifesto de conjuntos aprovados."""
    manifest_path = Path(path).resolve()
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise PackageSetError(f"manifesto ilegível: {error}") from error
    except ValueError as error:
        raise PackageSetError(f"manifesto não é JSON válido: {error}") from error
    if not isinstance(payload, dict) or payload.get("schema") != 1:
        raise PackageSetError("manifesto precisa de schema 1")
    base = manifest_path.parent
    raw_sets = payload.get("sets")
    if not isinstance(raw_sets, dict) or not raw_sets:
        raise PackageSetError("manifesto sem conjuntos aprovados")
    ordered: Dict[str, ReleaseSet] = {}
    # Uma passagem resolve bases declaradas antes; depois resolve as pendentes.
    remaining = dict(raw_sets)
    while remaining:
        progressed = False
        for name in list(remaining):
            raw = remaining[name]
            if isinstance(raw, dict) and "base" in raw and raw["base"] not in ordered:
                continue
            ordered[name] = _expand_set(name, raw, base, ordered)
            del remaining[name]
            progressed = True
        if not progressed:
            raise PackageSetError("dependência de base inválida ou ciclo nos conjuntos")
    rollback_payload = payload.get("rollback_host")
    if not isinstance(rollback_payload, dict):
        raise PackageSetError("manifesto sem rollback_host")
    rollback_host = _parse_package(rollback_payload, base, "rollback_host")
    if rollback_host.name != "advbr-websigner":
        raise PackageSetError("rollback_host precisa ser advbr-websigner")
    return ApprovedManifest(
        path=manifest_path,
        schema=1,
        sets=ordered,
        rollback_host=rollback_host,
    )


# ----------------------------------------------------------------------
# Verificação de artefatos locais
# ----------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _run(args: Sequence[str], timeout: float = 30.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(args),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        check=False,
        env={"LC_ALL": "C", "PATH": "/usr/bin"},
    )


def _parse_fields(output: str) -> Dict[str, str]:
    fields: Dict[str, str] = {}
    for line in output.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        fields.setdefault(key.strip(), value.strip())
    return fields


def artifact_metadata(path: Path) -> Dict[str, str]:
    """Metadados de ``pacman -Qip`` do artefato local."""
    result = _run(["pacman", "-Qip", str(path)])
    if result.returncode != 0:
        raise PackageSetError(f"pacman -Qip falhou para {path}: {result.stderr.strip()}")
    return _parse_fields(result.stdout)


def installed_metadata(name: str) -> Dict[str, str]:
    result = _run(["pacman", "-Qi", name])
    if result.returncode != 0:
        raise PackageSetError(f"pacote não instalado: {name}")
    return _parse_fields(result.stdout)


def verify_artifact(spec: PackageSpec) -> Dict[str, str]:
    """Confere arquivo local, hash aprovado e identidade do pacote."""
    path = spec.artifact
    if path.is_symlink() or not path.is_file():
        raise PackageSetError(f"artefato ausente ou indireto: {path}")
    actual = sha256_file(path)
    if actual != spec.sha256:
        raise PackageSetError(f"sha256 divergente para {path}")
    metadata = artifact_metadata(path)
    expected = {
        "Name": spec.name,
        "Version": spec.version,
        "Architecture": spec.arch,
    }
    for field, value in expected.items():
        if metadata.get(field) != value:
            raise PackageSetError(
                f"{path}: {field} divergente ({metadata.get(field)!r} != {value!r})"
            )
    return metadata


def verify_installed(spec: PackageSpec, artifact_meta: Optional[Mapping[str, str]] = None) -> None:
    """Confere que o pacote instalado corresponde ao artefato local aprovado."""
    installed = installed_metadata(spec.name)
    for field in METADATA_FIELDS:
        if installed.get(field) != (artifact_meta or {}).get(field):
            raise PackageSetError(
                f"{spec.name}: metadado {field} diverge do artefato local aprovado"
            )
    result = _run(["pacman", "-Qkk", spec.name])
    if result.returncode != 0 or "0 altered files" not in result.stdout:
        raise PackageSetError(f"{spec.name}: pacman -Qkk reprovou integridade")


def verify_all_artifacts(manifest: ApprovedManifest) -> Dict[str, Dict[str, str]]:
    """Confere todos os artefatos aprovados, inclusive a base e a revisão nova."""
    results: Dict[str, Dict[str, str]] = {}
    seen: Dict[Path, PackageSpec] = {}
    specs: List[PackageSpec] = [manifest.rollback_host]
    for release_set in manifest.sets.values():
        specs.extend(release_set.packages.values())
    for spec in specs:
        previous = seen.get(spec.artifact)
        if previous is not None and previous.sha256 != spec.sha256:
            raise PackageSetError(f"mesmo artefato com hashes divergentes: {spec.artifact}")
        seen[spec.artifact] = spec
    for spec in specs:
        key = str(spec.artifact)
        if key not in results:
            results[key] = verify_artifact(spec)
    return results


# ----------------------------------------------------------------------
# Correspondência entre pacotes instalados e conjuntos aprovados
# ----------------------------------------------------------------------
def match_installed(
    manifest: ApprovedManifest,
    installed: Mapping[str, str],
    host_version: Optional[str] = None,
    require_host: bool = True,
) -> ReleaseSet:
    """Escolhe o conjunto aprovado compatível com o estado instalado.

    ``installed`` mapeia nome -> versão somente dos pacotes de componente
    presentes. Um subconjunto é aceito (instalação parcial/interrompida) desde
    que todas as versões presentes pertençam ao mesmo conjunto aprovado.
    Mistura de revisões de conjuntos diferentes é recusada.
    """
    actual_host = host_version
    if actual_host is None:
        query = _run(["pacman", "-Q", "advbr-websigner"])
        if query.returncode != 0 or not query.stdout.strip():
            if require_host:
                raise PackageSetError("hospedeiro advbr-websigner não instalado")
            actual_host = None
        else:
            parts = query.stdout.strip().split()
            actual_host = parts[-1]
    unknown = {name for name in installed if name not in COMPONENT_PACKAGES}
    if unknown:
        raise PackageSetError("pacote de componente desconhecido: " + ", ".join(sorted(unknown)))
    candidates = []
    for release_set in manifest.sets.values():
        if actual_host is not None:
            if release_set.host.version != actual_host:
                continue
        elif require_host:
            continue
        consistent = True
        for name, version in installed.items():
            spec = release_set.packages.get(name)
            if spec is None or spec.version != version:
                consistent = False
                break
        if consistent:
            candidates.append(release_set)
    if not candidates:
        detail = ", ".join(f"{k} {v}" for k, v in sorted(installed.items())) or "nenhum componente"
        raise PackageSetError(
            f"conjunto instalado não aprovado (host {actual_host or '?'}: {detail})"
        )
    # Se mais de um conjunto casa (ex.: só o hospedeiro ou subconjunto comum),
    # devolve o primeiro declarado no manifesto; todos os pacotes presentes
    # foram validados contra o conjunto escolhido.
    return candidates[0]


__all__ = [
    "ApprovedManifest",
    "COMPONENT_PACKAGES",
    "KNOWN_PACKAGES",
    "METADATA_FIELDS",
    "PackageSetError",
    "PackageSpec",
    "ReleaseSet",
    "artifact_metadata",
    "installed_metadata",
    "load_manifest",
    "match_installed",
    "sha256_file",
    "verify_all_artifacts",
    "verify_artifact",
    "verify_installed",
]
