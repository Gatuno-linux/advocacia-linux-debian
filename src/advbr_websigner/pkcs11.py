"""Leitura de verdade dos módulos p11-kit (auditoria M2).

O defeito que este módulo corrige: o diagnóstico agrupava duplicatas pelo
**nome do arquivo** ``.module``, aprovava o isolamento do Brave se *qualquer*
módulo contivesse a palavra ``brave`` e conferia as dependências da biblioteca
do AdvBr em vez da biblioteca realmente configurada. Resultado: dava garantia
de algo que não tinha sido verificado.

Aqui o módulo é resolvido como o ``p11-kit`` resolve: arquivo de usuário
sobrepõe o de sistema com o mesmo nome, ``enable-in: none`` está desligado, e a
identidade do driver é o **arquivo real** apontado por ``module:`` (ou o comando
de ``remote:``), não o nome do arquivo de configuração.

Nada aqui abre sessão com o token, lê certificado ou chama a biblioteca.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .paths import config_home

#: Programas que não podem ver o token (o Brave é o caso de uso, mas o
#: isolamento é verificado nos três nomes que ele usa na configuração).
BRAVE_NAMES = ("brave", "brave-browser", "brave-origin")

#: Diretórios na ordem de precedência do p11-kit no Linux.
SYSTEM_DIR = "/etc/pkcs11/modules"


def user_dir() -> str:
    return os.path.join(config_home(), "pkcs11", "modules")


@dataclass
class ModuleConfig:
    """Um arquivo ``.module`` já interpretado."""

    name: str
    path: str
    source: str  # "usuario" | "sistema"
    module: Optional[str] = None
    remote: Optional[str] = None
    enable_in: Optional[str] = None
    disable_in: Optional[str] = None
    options: Optional[str] = None
    raw: Dict[str, str] = field(default_factory=dict)

    # -- estados --------------------------------------------------------
    @property
    def disabled(self) -> bool:
        """``enable-in: none`` desliga o módulo por completo."""
        return (self.enable_in or "").strip().lower() in ("none", "no", "false")

    @property
    def programs_forbidden(self) -> List[str]:
        return _split_programs(self.disable_in)

    @property
    def programs_allowed(self) -> List[str]:
        return _split_programs(self.enable_in)

    def forbids(self, program: str) -> bool:
        return program.strip().lower() in {p.lower() for p in self.programs_forbidden}

    def library_path(self) -> Optional[str]:
        """Caminho do ``module:`` (sem resolver link)."""
        if not self.module:
            return None
        # p11-kit aceita ``$VAR``; expandir é seguro e não executa nada.
        return os.path.expandvars(os.path.expanduser(self.module.strip()))

    def library_real(self) -> Optional[str]:
        """Caminho real (links resolvidos) da biblioteca configurada."""
        path = self.library_path()
        if not path:
            return None
        try:
            return os.path.realpath(path) if os.path.exists(path) else None
        except OSError:  # pragma: no cover
            return None

    def identity(self) -> Optional[Tuple[object, ...]]:
        """Identidade do driver: inode da biblioteca, ou o comando remoto."""
        if self.remote:
            return ("remote", " ".join(self.remote.split()))
        real = self.library_real()
        if real is None:
            return None
        try:
            info = os.stat(real)
        except OSError:  # pragma: no cover
            return ("path", real)
        return ("file", info.st_dev, info.st_ino)

    def as_dict(self) -> Dict[str, object]:
        return {
            "nome": self.name,
            "arquivo": self.path,
            "origem": self.source,
            "modulo": self.module,
            "remoto": bool(self.remote),
            "desativado": self.disabled,
            "proibe": self.programs_forbidden,
            "biblioteca_real": self.library_real(),
        }


def _split_programs(value: Optional[str]) -> List[str]:
    if not value:
        return []
    parts: List[str] = []
    for chunk in value.replace(",", ";").split(";"):
        item = chunk.strip()
        if item:
            parts.append(item)
    return parts


def _parse_file(path: str, name: str, source: str) -> Optional[ModuleConfig]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError:
        return None
    raw: Dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        raw.setdefault(key.strip().lower(), value.strip())
    return ModuleConfig(
        name=name,
        path=path,
        source=source,
        module=raw.get("module"),
        remote=raw.get("remote"),
        enable_in=raw.get("enable-in"),
        disable_in=raw.get("disable-in"),
        options=raw.get("options"),
        raw=raw,
    )


def scan(directories: Optional[List[Tuple[str, str]]] = None) -> List[ModuleConfig]:
    """Lê todos os ``.module`` e aplica a precedência de usuário sobre sistema."""
    pairs = directories or [(user_dir(), "usuario"), (SYSTEM_DIR, "sistema")]
    found: Dict[str, ModuleConfig] = {}
    for directory, source in pairs:
        try:
            entries = sorted(os.listdir(directory))
        except OSError:
            continue
        for entry in entries:
            if not entry.endswith(".module"):
                continue
            name = entry[: -len(".module")]
            config = _parse_file(os.path.join(directory, entry), name, source)
            if config is None:
                continue
            # Usuário sobrepõe sistema com o mesmo nome (regra do p11-kit).
            if name in found and found[name].source == "usuario":
                continue
            found[name] = config
    return [found[name] for name in sorted(found)]


def active(modules: List[ModuleConfig]) -> List[ModuleConfig]:
    """Módulos que o p11-kit carregaria (não desligados por ``enable-in``)."""
    return [module for module in modules if not module.disabled]


def duplicates(modules: List[ModuleConfig]) -> Dict[str, List[str]]:
    """Agrupa módulos **ativos** que apontam para o mesmo driver.

    A chave é a identidade real (inode da biblioteca ou comando remoto), nunca o
    nome do arquivo: dois nomes diferentes para o mesmo ``.so`` eram justamente
    o caso que passava batido.
    """
    groups: Dict[str, List[str]] = {}
    for module in active(modules):
        identity = module.identity()
        if identity is None:
            continue
        key = repr(identity)
        groups.setdefault(key, []).append(module.path)
    return {key: paths for key, paths in groups.items() if len(paths) > 1}


def brave_report(modules: List[ModuleConfig]) -> Dict[str, object]:
    """Verifica o isolamento do Brave em **cada** módulo ativo.

    ``ok`` só quando todo módulo ativo que oferece o token proíbe os três nomes.
    Um módulo protegido e outro desprotegido é ``incompleto``, não ``ok``.
    """
    problems: List[str] = []
    checked = 0
    for module in active(modules):
        if module.remote is None and module.library_path() is None:
            continue
        checked += 1
        missing = [name for name in BRAVE_NAMES if not module.forbids(name)]
        if missing:
            problems.append(f"{module.name}: falta {', '.join(missing)}")
    if checked == 0:
        return {"estado": "nada_a_verificar", "problemas": [], "verificados": 0}
    if problems:
        return {"estado": "incompleto", "problemas": problems, "verificados": checked}
    return {"estado": "ok", "problemas": [], "verificados": checked}


def summary() -> Dict[str, object]:
    """Retrato curto para o ``advbrctl`` (sem tocar no token)."""
    modules = scan()
    return {
        "diretorios": [user_dir(), SYSTEM_DIR],
        "modulos": [module.as_dict() for module in modules],
        "duplicados": duplicates(modules),
        "brave": brave_report(modules),
    }


__all__ = [
    "BRAVE_NAMES",
    "ModuleConfig",
    "SYSTEM_DIR",
    "active",
    "brave_report",
    "duplicates",
    "scan",
    "summary",
    "user_dir",
]
