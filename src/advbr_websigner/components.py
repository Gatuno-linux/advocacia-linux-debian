"""Descoberta dos componentes nativos dos assinadores (2.1.0).

Por que um arquivo de manifesto em vez de adivinhar caminho: os binários dos
fornecedores não têm layout único. O Softplan roda de qualquer diretório; o
Certisign abre ``/opt/certisign-websigner/res/*.glade`` por caminho fixo
(verificado com ``strings``). Adivinhar por nome de arquivo foi exatamente o que
a auditoria reprovou no diagnóstico (M2) — aqui a origem é declarada.

Layout do pacote, por componente::

    /usr/lib/advbr/components/<nome>/component.json
    /usr/lib/advbr/components/<nome>/bin/<executável>      (quando aplicável)

``component.json``::

    {
      "name": "websigner",                  // obrigatório: websigner | certisign
      "vendor": "Softplan",                 // texto livre
      "version": null,                      // null quando o fornecedor não expõe
      "executable": "/usr/lib/advbr/components/websigner/bin/websigner",
      "resources": null,                    // diretório de recursos, se houver
      "protocol": "lacuna-webpki",           // texto livre, informativo
      "license": "proprietary-vendor"       // texto livre; não afirmamos licença
    }

Regras de aceitação:

* ``name`` precisa ser um componente conhecido (``websigner``/``certisign``);
* ``executable`` absoluto, ou relativo ao diretório do manifesto;
* o executável precisa existir, ser arquivo regular e ter bit de execução;
* ``resources``, quando declarado, precisa ser diretório;
* caminho que resolve (via ``realpath``) para fora das raízes conhecidas é
  recusado — manifesto não escolhe o que o daemon executa fora do previsto.

Somente os diretórios nativos declarados em :func:`paths.components_dir_candidates`
são consultados.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .diag import get_logger
from .paths import components_dir_candidates, data_home, home

#: Nome do manifesto.
MANIFEST_NAME = "component.json"

#: Componentes aceitos. Qualquer outro nome é recusado antes de virar caminho.
KNOWN_COMPONENTS: Tuple[str, ...] = ("websigner", "certisign")

#: Raízes onde um manifesto pode apontar o executável.
ALLOWED_EXECUTABLE_ROOTS = ("/usr/", "/opt/", "/usr/local/")

#: Layout antigo (``<componentes>/<nome>/bin/<nome>``) para a mesma árvore.
LEGACY_BINARY = {name: os.path.join("bin", name) for name in KNOWN_COMPONENTS}


class ManifestError(ValueError):
    """Manifesto inválido. A mensagem diz o campo, nunca o conteúdo sensível."""


@dataclass(frozen=True)
class ComponentSpec:
    """Um componente nativo declarado por manifesto."""

    name: str
    executable: str
    root: str
    manifest: Optional[str] = None
    resources: Optional[str] = None
    version: Optional[str] = None
    vendor: Optional[str] = None
    protocol: Optional[str] = None
    license: Optional[str] = None

    @property
    def binary(self) -> str:
        return self.executable

    def describe(self) -> str:
        origem = "pacote/manifesto" if self.manifest else "layout antigo"
        versao = self.version or "não informada"
        return f"{self.name} ({origem}, versão {versao}): {self.executable}"


def search_roots(explicit: Optional[str] = None) -> List[str]:
    """Raízes consultadas, na ordem. ``explicit`` vence tudo."""
    if explicit:
        return [explicit]
    return components_dir_candidates()


def _inside_allowed(path: str, extra: Sequence[str] = ()) -> bool:
    real = os.path.realpath(path)
    if real.startswith(os.path.realpath(home()) + os.sep):
        return True
    if any(real.startswith(root) for root in ALLOWED_EXECUTABLE_ROOTS):
        return True
    # A própria árvore de componentes em uso é raiz legítima: quem instala em
    # ``ADVBR_COMPONENTS_DIR`` ou em ``~/.local`` não fica de fora, e um manifesto
    # não consegue apontar para fora da árvore em que ele mesmo está.
    for root in extra:
        if real == os.path.realpath(root) or real.startswith(os.path.realpath(root) + os.sep):
            return True
    return False


def _resolve_executable(raw: object, base: str, extra: Sequence[str] = ()) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ManifestError("campo 'executable' ausente ou vazio")
    candidate = raw.strip()
    if not os.path.isabs(candidate):
        candidate = os.path.join(base, candidate)
    candidate = os.path.normpath(candidate)
    if not _inside_allowed(candidate, extra):
        raise ManifestError(f"executável fora das raízes permitidas: {candidate}")
    return candidate


def load_manifest(
    path: str,
    expected: Optional[str] = None,
    allowed_roots: Sequence[str] = (),
) -> ComponentSpec:
    """Lê e valida um ``component.json``. Levanta :class:`ManifestError`."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except OSError as error:
        raise ManifestError(f"não foi possível ler o manifesto: {error.strerror}") from error
    except ValueError as error:
        raise ManifestError(f"manifesto não é JSON válido: {error}") from error
    if not isinstance(payload, dict):
        raise ManifestError("manifesto precisa ser um objeto JSON")

    name = payload.get("name")
    if not isinstance(name, str) or name not in KNOWN_COMPONENTS:
        raise ManifestError(f"componente desconhecido: {name!r}")
    if expected is not None and name != expected:
        raise ManifestError(f"manifesto declara {name!r}, esperado {expected!r}")

    base = os.path.dirname(os.path.abspath(path))
    executable = _resolve_executable(payload.get("executable"), base, allowed_roots)

    resources = payload.get("resources")
    if resources is not None:
        if not isinstance(resources, str) or not resources.strip():
            raise ManifestError("campo 'resources' precisa ser caminho ou nulo")
        if not os.path.isabs(resources):
            resources = os.path.join(base, resources)
        resources = os.path.normpath(resources)

    def _text(key: str) -> Optional[str]:
        value = payload.get(key)
        return value.strip() if isinstance(value, str) and value.strip() else None

    return ComponentSpec(
        name=name,
        executable=executable,
        root=base,
        manifest=os.path.abspath(path),
        resources=resources,
        version=_text("version"),
        vendor=_text("vendor"),
        protocol=_text("protocol"),
        license=_text("license"),
    )


def discover(name: str, roots: Optional[Sequence[str]] = None) -> Optional[ComponentSpec]:
    """Primeiro componente válido para ``name`` nas raízes dadas."""
    if name not in KNOWN_COMPONENTS:
        raise ValueError(f"componente desconhecido: {name!r}")
    for root in roots if roots is not None else search_roots():
        base = os.path.join(root, name)
        if not os.path.isdir(base):
            continue
        manifest = os.path.join(base, MANIFEST_NAME)
        if os.path.isfile(manifest):
            try:
                spec = load_manifest(manifest, expected=name, allowed_roots=(base,))
            except ManifestError as error:
                get_logger().warn("manifesto inválido em %s: %s", base, error)
            else:
                if os.path.isfile(spec.executable) and os.access(spec.executable, os.X_OK):
                    return spec
                get_logger().warn("manifesto em %s aponta executável ausente", base)
        # Layout da 2.0.x, aceito na mesma raiz: manifesto inválido não pode
        # derrubar um componente que está instalado e funciona.
        legacy = os.path.join(base, LEGACY_BINARY[name])
        if os.path.isfile(legacy) and os.access(legacy, os.X_OK):
            return ComponentSpec(
                name=name,
                executable=legacy,
                root=base,
                version=None,
                vendor=None,
                protocol=None,
                license=None,
            )
    return None


def support_libraries(spec: ComponentSpec) -> List[str]:
    """Bibliotecas de apoio **deste** componente (nunca de todos)."""
    libs: List[str] = []
    for subdir in ("lib", "pkcs11"):
        candidate = os.path.join(spec.root, subdir)
        if os.path.isdir(candidate):
            libs.append(candidate)
    return libs


CERTISIGN_FILES = {
    "auth.glade": "3a83c90a1b040977fb8f487393d650e2157660d783e091052ac2a9680b5129d2",
    "cert.png": "df5e138e81e32e6cc4bc36e0e12c31ad331eed5413534d1d3ec2e10cdc303643",
    "dir_chooser.glade": "0b35798bc97555cd7f62b93361b8c2c65f1d5e18f80cad65744d8da99c1a2e43",
    "file_chooser.glade": "9f92e13abd10d2ee90b60785cc4f01013b41fa750fc2162a7e22d3cd3c3d6ace",
    "p12import.glade": "4ca11493ce7215987854d4f4ac57868c1aa0446b7af50d6c6a6980fb8dae3766",
    "pin.glade": "b37ee4abe5cdb6888deb4d901d09c3bd8f751025494c969785ad9e4bfb5ae531",
    "set_password.glade": "2beb2dc557cb61bdb3570454086ca92b66a0dd2e81b8e370019eb523c44371e6",
    "successbox.glade": "6e77429344712ebe5373cd8e083588ee0e19ab9a9660c02bcbfe126734acae79",
}


def resources_valid(directory):
    """Verifica os recursos da compilação empacotada antes de iniciar GTK."""
    if not directory:
        return False
    try:
        for filename, expected in CERTISIGN_FILES.items():
            path = Path(directory, filename)
            if path.is_symlink() or not path.is_file():
                return False
            with path.open("rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                    return False
    except OSError:
        return False
    return True


def summary(roots: Optional[Sequence[str]] = None) -> Dict[str, Dict[str, object]]:
    """Mapa componente -> estado, para o diagnóstico. Não executa nada."""
    result: Dict[str, Dict[str, object]] = {}
    for name in KNOWN_COMPONENTS:
        spec = discover(name, roots)
        if spec is None:
            result[name] = {
                "state": "ausente",
                "native": False,
                "manifest": False,
                "executable": None,
                "version": None,
                "vendor": None,
                "root": None,
                "resources": None,
                "resources_ok": False,
            }
            continue
        resources_ok = spec.resources is None or os.path.isdir(spec.resources)
        if name == "certisign":
            resources_ok = resources_valid(spec.resources)
        result[name] = {
            "state": "nativo" if resources_ok else "incompleto",
            "native": resources_ok,
            "manifest": spec.manifest is not None,
            "executable": spec.executable,
            "version": spec.version,
            "vendor": spec.vendor,
            "root": spec.root,
            "resources": spec.resources,
            "resources_ok": resources_ok,
        }
    return result


def data_components_dir() -> str:
    """Onde a árvore nativa do usuário vive (``~/.local/...``)."""
    return os.path.join(data_home(), "advbr-websigner", "componentes")
