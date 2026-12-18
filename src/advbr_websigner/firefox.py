"""Leitura somente leitura de manifestos e perfis do Firefox (diagnóstico 2.1.0).

O diagnóstico do browser precisa distinguir três coisas que antes apareciam
como uma só:

* manifesto **instalado** (existe em algum diretório de busca do Firefox);
* manifesto **efetivamente selecionado** (o primeiro na ordem de precedência —
  um manifesto de usuário pode sombrear o de sistema, inclusive apontando para
  um lançador antigo);
* extensão WebSigner **instalada/ativa** no perfil quando isso pode ser lido de
  ``extensions.json`` sem abrir dados pessoais, certificados ou histórico.

Nada aqui escreve, altera banco do Firefox ou faz chamada de rede.
"""

from __future__ import annotations

import configparser
import json
import os
from typing import Dict, Iterable, List, Optional, Sequence

from .paths import config_home, home

#: Manifestos conhecidos e o programa que cada um deve executar.
MANIFEST_PROGRAMS = {
    "br.com.softplan.webpki": "/usr/bin/advbr-websigner",
    "br.com.certisign.websigner": "/usr/bin/advbr-certisign",
}

#: Extensões compatíveis com cada manifesto (o Firefox aceita a lista do
#: manifesto; aqui é a mesma lista, sem ampliar permissões).
MANIFEST_EXTENSIONS = {
    "br.com.softplan.webpki": (
        "websigner@softplan_com_br",
        "websigner@softplan.com.br",
    ),
    "br.com.certisign.websigner": (
        "websigner@certisign.com.br",
    ),
}

MANIFEST_DIRS_ORDER = (
    ("usuario", "~/.mozilla/native-messaging-hosts"),
    ("usuario", "$XDG_CONFIG_HOME/mozilla/native-messaging-hosts"),
    ("sistema", "/usr/lib/mozilla/native-messaging-hosts"),
    ("sistema", "/usr/lib64/mozilla/native-messaging-hosts"),
)


def manifest_dirs() -> List[str]:
    """Diretórios de manifestos na ordem de precedência do Firefox no Linux."""
    expanded = []
    for _source, raw in MANIFEST_DIRS_ORDER:
        if raw.startswith("~/"):
            value = os.path.join(home(), raw[2:])
        elif raw.startswith("$XDG_CONFIG_HOME/"):
            value = os.path.join(config_home(), raw[len("$XDG_CONFIG_HOME/"):])
        else:
            value = raw
        if value not in expanded:
            expanded.append(value)
    return expanded


def manifest_source(path: str) -> str:
    for source, raw in MANIFEST_DIRS_ORDER:
        if raw.startswith("~/"):
            candidate = os.path.join(home(), raw[2:])
        elif raw.startswith("$XDG_CONFIG_HOME/"):
            candidate = os.path.join(config_home(), raw[len("$XDG_CONFIG_HOME/"):])
        else:
            candidate = raw
        if os.path.abspath(path).startswith(os.path.abspath(candidate) + os.sep):
            return source
    return "desconhecida"


def installed_manifests(name: str, directories: Optional[Sequence[str]] = None) -> List[str]:
    dirs = list(directories) if directories is not None else manifest_dirs()
    found = []
    seen_real = set()
    for directory in dirs:
        path = os.path.join(directory, f"{name}.json")
        if not os.path.lexists(path):
            continue
        # /usr/lib64 é link para /usr/lib no Arch: o mesmo arquivo físico não
        # pode aparecer duas vezes como se um manifesto sombreasse o outro.
        try:
            real = os.path.realpath(path)
        except OSError:
            real = path
        if real in seen_real:
            continue
        seen_real.add(real)
        found.append(path)
    return found


def read_manifest(path: str) -> Dict[str, object]:
    result: Dict[str, object] = {
        "path": path,
        "source": manifest_source(path),
        "valid_json": False,
        "data": None,
        "error": "",
        "target": "",
        "type": "",
        "allowed": [],
        "name": "",
    }
    if os.path.islink(path):
        result["error"] = "manifesto é link simbólico"
        return result
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as error:
        result["error"] = f"JSON inválido: {error}"
        return result
    if not isinstance(data, dict):
        result["error"] = "JSON não é objeto"
        return result
    result.update(
        {
            "valid_json": True,
            "data": data,
            "name": str(data.get("name", "")),
            "target": str(data.get("path", "")),
            "type": str(data.get("type", "")),
            "allowed": list(data.get("allowed_extensions") or data.get("allowed_origins") or []),
        }
    )
    return result


def inspect_manifest(
    name: str,
    directories: Optional[Sequence[str]] = None,
) -> Dict[str, object]:
    """Instalado x efetivamente selecionado, com sombreamento explícito."""
    paths = installed_manifests(name, directories)
    effective = read_manifest(paths[0]) if paths else None
    shadowed = paths[1:]
    info: Dict[str, object] = {
        "name": name,
        "installed": paths,
        "effective": effective,
        "shadowed": shadowed,
        "shadowing": bool(paths and len(paths) > 1),
        "expected_target": MANIFEST_PROGRAMS.get(name, ""),
        "expected_extensions": list(MANIFEST_EXTENSIONS.get(name, ())),
    }
    return info


def profile_entries() -> List[Dict[str, str]]:
    """Perfis declarados em profiles.ini (sem abrir dados pessoais)."""
    roots = [
        os.path.join(config_home(), "mozilla", "firefox"),
        os.path.join(home(), ".mozilla", "firefox"),
    ]
    seen = set()
    profiles: List[Dict[str, str]] = []
    for root in roots:
        ini = os.path.join(root, "profiles.ini")
        if not os.path.isfile(ini) or ini in seen:
            continue
        seen.add(ini)
        parser = configparser.RawConfigParser()
        try:
            parser.read(ini, encoding="utf-8")
        except (OSError, configparser.Error):
            continue
        for section in parser.sections():
            if not section.startswith("Profile"):
                continue
            path = parser.get(section, "Path", fallback="").strip()
            if not path:
                continue
            is_relative = parser.get(section, "IsRelative", fallback="1").strip() != "0"
            full = os.path.join(root, path) if is_relative else path
            if full in seen:
                continue
            seen.add(full)
            name = parser.get(section, "Name", fallback=os.path.basename(path)).strip()
            profiles.append({"name": name or os.path.basename(path), "path": full})
    return profiles


def _read_extensions_json(path: str) -> Optional[List[Dict[str, object]]]:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return None
    if isinstance(payload, dict):
        addons = payload.get("addons", [])
        if isinstance(addons, dict):
            addons = list(addons.values())
    else:
        addons = payload
    if not isinstance(addons, list):
        return None
    return [entry for entry in addons if isinstance(entry, dict)]


def extension_status(
    extension_ids: Sequence[str],
    profiles: Optional[Sequence[Dict[str, str]]] = None,
) -> Dict[str, object]:
    """Estado de cada extensão nos perfis identificados.

    Estados por perfil: ``ativa``, ``desativada``, ``ausente`` ou
    ``desconhecida`` (perfil sem ``extensions.json`` legível). O estado geral
    segue: ativa se houver qualquer perfil ativo; senão desativada; senão
    ausente quando todos os perfis foram lidos; senão desconhecida.
    """
    entries = list(profiles) if profiles is not None else profile_entries()
    per_id: Dict[str, Dict[str, object]] = {}
    for ext_id in extension_ids:
        details: Dict[str, Dict[str, object]] = {}
        for profile in entries:
            ext_file = os.path.join(profile["path"], "extensions.json")
            addons = _read_extensions_json(ext_file)
            profile_name = profile["name"]
            if addons is None:
                details[profile_name] = {"state": "desconhecida"}
                continue
            found = [item for item in addons if item.get("id") == ext_id]
            if not found:
                details[profile_name] = {"state": "ausente"}
                continue
            active_entry = None
            versions = set()
            for item in found:
                if isinstance(item.get("version"), str):
                    versions.add(item["version"])
                if (item.get("active") is True and not item.get("userDisabled")
                        and not item.get("appDisabled")):
                    active_entry = item
            if active_entry is not None:
                details[profile_name] = {
                    "state": "ativa",
                    "version": active_entry.get("version"),
                }
            else:
                details[profile_name] = {
                    "state": "desativada",
                    "versions": sorted(versions),
                }
        states = [item["state"] for item in details.values()]
        if not entries:
            overall = "desconhecida"
        elif "ativa" in states:
            overall = "ativa"
        elif "desativada" in states:
            overall = "desativada"
        elif states and all(state == "ausente" for state in states):
            overall = "ausente"
        else:
            overall = "desconhecida"
        per_id[ext_id] = {"state": overall, "profiles": details}

    # Estado agregado para o conjunto de extensões compatíveis do manifesto.
    all_states = [str(info["state"]) for info in per_id.values()]
    if "ativa" in all_states:
        aggregate = "ativa"
    elif "desativada" in all_states:
        aggregate = "desativada"
    elif all_states and all(state == "ausente" for state in all_states):
        aggregate = "ausente"
    else:
        aggregate = "desconhecida"
    active = [
        ext_id for ext_id, info in per_id.items() if info["state"] == "ativa"
    ]
    return {
        "profiles": entries,
        "profiles_identified": len(entries),
        "per_extension": per_id,
        "state": aggregate,
        "active": active,
    }


__all__ = [
    "MANIFEST_EXTENSIONS",
    "MANIFEST_PROGRAMS",
    "extension_status",
    "inspect_manifest",
    "installed_manifests",
    "manifest_dirs",
    "manifest_source",
    "profile_entries",
    "read_manifest",
]
