"""Resolução de caminhos: XDG Base Directory, runtime privado, componentes.

Princípios:

* nada de ``/home/<usuario>`` fixo — o pacote é instalado uma vez e serve
  qualquer conta;
* o diretório de runtime é **privado** (``0700``) e validado antes do uso;
* caminho vindo do ambiente nunca é aceito sem checagem de dono, modo e tipo
  (symlink é recusado nos pontos onde ele permitiria escrita fora daqui);
* ``XDG_RUNTIME_DIR`` ausente ou inválido cai em ``/tmp/advbr-websigner-<uid>``,
  criado com ``0700`` e revalidado a cada execução.

Somente leitura de ambiente: nada aqui cria arquivo sem pedido explícito.
"""

from __future__ import annotations

import os
import stat
from typing import Iterable, List, Optional

from .errors import SecurityError

#: Nome do diretório de runtime dentro de ``XDG_RUNTIME_DIR``.
RUNTIME_SUBDIR = "advbr-websigner"

#: Nome do socket por componente. Cada assinador tem sessão própria: o
#: Softplan/Lacuna e o Certisign não compartilham processo, cache de PIN nem
#: display, exatamente como no arranjo atual (dois manifestos, dois executáveis).
SOCKET_NAMES = {"websigner": "s.sock", "certisign": "c.sock"}

#: Nome do socket **administrativo** (``advbrctl``). Ele é separado do socket
#: que o navegador usa: mensagem de controle nunca entra pelo canal do Firefox
#: (auditoria M3).
ADMIN_SOCKET_NAME = "ctl.sock"

#: Componentes válidos. Qualquer outro valor é recusado **antes** de derivar
#: caminho de socket ou de trava — a auditoria M3 apontou que um componente
#: desconhecido caía em ``s.sock`` mas gerava trava diferente, permitindo duas
#: instâncias sobre o mesmo socket.
COMPONENTS = ("websigner", "certisign")
SOCKET_NAME = "s.sock"
LOCK_NAME = "lock"
LOG_DIR_NAME = "log"


def uid() -> int:
    """UID efetivo do processo."""
    return os.geteuid()


def int_from_env(name: str, default: int) -> int:
    """Lê um inteiro do ambiente; em qualquer erro devolve ``default``."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw, 10)
    except ValueError:
        return default


def float_from_env(name: str, default: float) -> float:
    """Lê um número (aceita decimal) do ambiente; erro devolve ``default``."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw.replace(",", "."))
    except ValueError:
        return default


def bool_from_env(name: str, default: bool = False) -> bool:
    """Lê um booleano do ambiente (``1``/``true``/``yes``/``on``)."""
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on", "sim")


def _xdg(name: str, fallback: str) -> str:
    value = os.environ.get(name, "").strip()
    if value and os.path.isabs(value):
        return value
    return fallback


def home() -> str:
    """Home do usuário, sem confiar cegamente em ``$HOME``."""
    value = os.environ.get("HOME", "").strip()
    if value and os.path.isabs(value):
        return value
    return os.path.expanduser("~")


def config_home() -> str:
    return _xdg("XDG_CONFIG_HOME", os.path.join(home(), ".config"))


def data_home() -> str:
    return _xdg("XDG_DATA_HOME", os.path.join(home(), ".local", "share"))


def state_home() -> str:
    return _xdg("XDG_STATE_HOME", os.path.join(home(), ".local", "state"))


def runtime_home() -> Optional[str]:
    """``XDG_RUNTIME_DIR``, se existir e for de fato do usuário (``0700``)."""
    value = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if not value or not os.path.isabs(value):
        return None
    try:
        info = os.lstat(value)
    except OSError:
        return None
    if not stat.S_ISDIR(info.st_mode):
        return None
    if info.st_uid != uid():
        return None
    if info.st_mode & 0o077:
        return None
    return value


def runtime_dir() -> str:
    """Diretório de runtime privado do advbr-websigner (sem criar).

    ``$XDG_RUNTIME_DIR/advbr-websigner-<uid>`` quando disponível — o sufixo
    mantém o mesmo nome mesmo se algo montar o runtime de outro usuário — e
    ``/tmp/advbr-websigner-<uid>`` como alternativa documentada.
    """
    base = runtime_home()
    if base:
        return os.path.join(base, f"{RUNTIME_SUBDIR}-{uid()}")
    return os.path.join("/tmp", f"{RUNTIME_SUBDIR}-{uid()}")


def validate_component(component: str) -> str:
    """Valida o nome do componente antes de derivar qualquer caminho.

    Devolve o nome normalizado. Levanta :class:`SecurityError` para valor
    desconhecido — nunca "cai no padrão", porque o padrão silencioso era
    justamente o defeito.
    """
    from .errors import SecurityError

    value = (component or "").strip().lower()
    if value not in COMPONENTS:
        raise SecurityError(
            f"componente inválido: {value!r} (aceitos: {', '.join(COMPONENTS)})"
        )
    return value


def socket_path(component: str = "websigner") -> str:
    """Caminho do socket do componente (``websigner`` ou ``certisign``)."""
    name = SOCKET_NAMES[validate_component(component)]
    return os.path.join(runtime_dir(), name)


def admin_socket_path(component: str = "websigner") -> str:
    """Caminho do socket administrativo (``advbrctl``), separado do navegador."""
    name = ADMIN_SOCKET_NAME if validate_component(component) == "websigner" else "cert-ctl.sock"
    return os.path.join(runtime_dir(), name)


def lock_path(component: str = "websigner") -> str:
    """Caminho da trava do componente (``lock`` ou ``lock-<componente>``)."""
    name = validate_component(component)
    if name == "websigner":
        return os.path.join(runtime_dir(), LOCK_NAME)
    return os.path.join(runtime_dir(), f"{LOCK_NAME}-{name}")


def xauthority_path(display: str) -> str:
    """Caminho do Xauthority privado da sessão Xwayland de ``display``."""
    suffix = display.lstrip(":").replace("/", "_") or "0"
    return os.path.join(runtime_dir(), f"Xauthority-{suffix}")


def log_dir() -> str:
    return os.path.join(state_home(), RUNTIME_SUBDIR, LOG_DIR_NAME)


def components_dir_candidates() -> List[str]:
    """Candidatos de diretório de componentes, em ordem de precedência.

    1. ``ADVBR_COMPONENTS_DIR`` (explícito sempre vence);
    2. ``/usr/lib/advbr/components`` (pacotes Arch da 2.1.0, com manifesto);
    3. árvore nativa do usuário: ``$XDG_DATA_HOME/advbr-websigner/componentes``;
    4. ``~/.local/lib/advbr/components`` (instalação de usuário da 2.1.0);
    5. ``/usr/lib/advbr/componentes`` (layout da 2.0.x, ainda aceito).
    """
    explicit = os.environ.get("ADVBR_COMPONENTS_DIR", "").strip()
    candidates: List[str] = []
    if explicit:
        candidates.append(explicit)
    candidates.append("/usr/lib/advbr/components")
    candidates.append(os.path.join(data_home(), RUNTIME_SUBDIR, "componentes"))
    candidates.append(os.path.join(home(), ".local", "lib", "advbr", "components"))
    candidates.append("/usr/lib/advbr/componentes")
    return candidates


def find_components_dir() -> Optional[str]:
    """Primeiro diretório de componentes que existe, ou ``None``."""
    for candidate in components_dir_candidates():
        if os.path.isdir(candidate):
            return candidate
    return None


def ensure_private_dir(path: str, must_be_empty: bool = False) -> str:
    """Cria (se preciso) e valida um diretório privado do usuário.

    Recusa symlink, dono diferente do usuário efetivo e qualquer bit de grupo
    ou outros. Ajusta o modo para ``0700`` quando o diretório já existe com
    modo mais permissivo — mas nunca "conserta" dono: dono errado é recusa.
    """
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        parent = os.path.dirname(path) or "."
        if not os.path.isdir(parent):
            raise SecurityError(f"o diretório pai de {path} não existe")
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
        info = os.lstat(path)
    except OSError as error:
        raise SecurityError(f"não foi possível inspecionar {path}: {error.strerror}")

    if stat.S_ISLNK(info.st_mode):
        raise SecurityError(f"{path} é um link simbólico; recusado")
    if not stat.S_ISDIR(info.st_mode):
        raise SecurityError(f"{path} não é um diretório")
    if info.st_uid != uid():
        raise SecurityError(f"{path} pertence ao uid {info.st_uid}, não a {uid()}")
    if info.st_mode & 0o077:
        try:
            os.chmod(path, 0o700)
        except OSError as error:
            raise SecurityError(
                f"{path} tem permissões amplas e não pôde ser corrigido: {error.strerror}"
            )
    if must_be_empty:
        try:
            if os.listdir(path):
                raise SecurityError(f"{path} deveria estar vazio")
        except OSError as error:
            raise SecurityError(f"não foi possível listar {path}: {error.strerror}")
    return path


def ensure_runtime_dir() -> str:
    """Garante o diretório de runtime privado e o devolve."""
    return ensure_private_dir(runtime_dir())


def ensure_log_dir() -> str:
    """Garante ``$XDG_STATE_HOME/advbr-websigner/log`` (``0700``)."""
    path = log_dir()
    parent = os.path.dirname(path)
    os.makedirs(parent, mode=0o700, exist_ok=True)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass
    if not os.path.isdir(path):
        os.mkdir(path, 0o700)
    return ensure_private_dir(path)


def first_existing(paths: Iterable[str]) -> Optional[str]:
    """Primeiro caminho existente da lista."""
    for path in paths:
        if path and os.path.exists(path):
            return path
    return None


__all__ = [
    "ADMIN_SOCKET_NAME",
    "COMPONENTS",
    "RUNTIME_SUBDIR",
    "SOCKET_NAME",
    "SOCKET_NAMES",
    "LOCK_NAME",
    "admin_socket_path",
    "validate_component",
    "uid",
    "int_from_env",
    "float_from_env",
    "bool_from_env",
    "home",
    "config_home",
    "data_home",
    "state_home",
    "runtime_home",
    "runtime_dir",
    "socket_path",
    "lock_path",
    "xauthority_path",
    "log_dir",
    "components_dir_candidates",
    "find_components_dir",
    "ensure_private_dir",
    "ensure_runtime_dir",
    "ensure_log_dir",
    "first_existing",
]
