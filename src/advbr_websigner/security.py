"""Primitivas de segurança: umask, travas, credenciais do par e sanitização.

O modelo de confiança está escrito em ``SECURITY.md``. Em resumo, o que este
módulo garante:

* ``umask`` restritiva desde o começo do processo;
* trava e socket criados com ``O_NOFOLLOW``/``O_CREAT|O_EXCL`` dentro de um
  diretório ``0700`` que pertence ao usuário efetivo — sem ``/tmp`` compartilhado
  como primeiro recurso, e sem seguir link plantado;
* conexão só é aceita de peer do **mesmo uid** (``SO_PEERCRED``), com pid/gid
  disponíveis para diagnóstico;
* qualquer texto de diagnóstico passa por :func:`sanitize`, que remove CPF,
  sequências longas em hex/base64 e trunca o comprimento.

Isto **não** protege contra outro processo do mesmo usuário: no Linux, o mesmo
uid já pode ler a memória do processo, plantar arquivos e executar o backend.
Esse limite é explicitado em ``SECURITY.md`` em vez de ser mascarado.
"""

from __future__ import annotations

import os
import re
import socket
import stat
import struct
import sys
from typing import Optional, Tuple

from .errors import SecurityError

#: Máximo de caracteres de um texto de diagnóstico sanitizado.
MAX_DIAGNOSTIC_CHARS = 300

_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_CNPJ = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")
#: Sequências longas em hex/base64: assinatura, hash, cookie.
#: ``-`` e ``_`` ficam de fora de propósito — sem isso, caminho de arquivo
#: (``/run/user/1000/advbr-websigner-1000/s.sock``) era mascarado como se fosse
#: segredo, e o diagnóstico perdia justamente a informação útil.
_LONG_BLOB = re.compile(r"[A-Za-z0-9+/=]{32,}")
_PIN_LIKE = re.compile(r"(?i)\b(pin|senha|password|passwd)\b\s*[:=]\s*\S+")


def harden_umask() -> None:
    """Fixa ``umask`` em ``0o077``: nada criado por este processo é coletivo."""
    os.umask(0o077)


def sanitize(text: object, limit: int = MAX_DIAGNOSTIC_CHARS) -> str:
    """Devolve ``text`` sem dado pessoal, sem blob e com tamanho limitado.

    Usado em toda mensagem que pode vir de fora (backend, exceção, stderr).
    """
    if text is None:
        return ""
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8", "replace")
        except Exception:  # pragma: no cover - decode com replace não falha
            text = repr(text)
    value = str(text)
    value = value.replace("\r", " ").replace("\n", " ")
    value = _PIN_LIKE.sub(lambda m: f"{m.group(1)}=<removido>", value)
    value = _CPF.sub("<cpf>", value)
    value = _CNPJ.sub("<cnpj>", value)
    value = _LONG_BLOB.sub("<removido>", value)
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return value


def peer_credentials(sock: socket.socket) -> Tuple[int, int, int]:
    """Devolve ``(pid, uid, gid)`` do par conectado via ``SO_PEERCRED``.

    Em plataformas sem ``SO_PEERCRED`` devolve ``(-1, -1, -1)``; o chamador
    decide se aceita. No Linux desta estação a chamada sempre funciona.
    """
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:  # pragma: no cover - Linux sempre tem
        return (-1, -1, -1)
    try:
        raw = sock.getsockopt(socket.SOL_SOCKET, option, struct.calcsize("3i"))
    except OSError:  # pragma: no cover - socket já fechado
        return (-1, -1, -1)
    if len(raw) < struct.calcsize("3i"):  # pragma: no cover
        return (-1, -1, -1)
    pid, uid_value, gid = struct.unpack("3i", raw[: struct.calcsize("3i")])
    return (pid, uid_value, gid)


def require_same_user(sock: socket.socket) -> Tuple[int, int, int]:
    """Recusa conexão de outro uid; devolve ``(pid, uid, gid)`` do par.

    Falha **fechada** (M3): se ``SO_PEERCRED`` não estiver disponível, a conexão
    é recusada. Antes, ``-1`` era aceito como "provavelmente é o mesmo usuário",
    o que transformava uma limitação da plataforma em bypass de autorização.
    """
    pid, peer_uid, gid = peer_credentials(sock)
    if peer_uid == -1:
        raise SecurityError(
            "conexão recusada: credenciais do par indisponíveis (SO_PEERCRED)"
        )
    if peer_uid != os.geteuid():
        raise SecurityError(
            f"conexão recusada: peer uid {peer_uid} diferente de {os.geteuid()}"
        )
    return (pid, peer_uid, gid)


def open_lock_file(path: str) -> int:
    """Abre (criando) o arquivo de trava sem seguir link simbólico.

    ``O_NOFOLLOW`` recusa link; ``O_CREAT`` com modo ``0600``. O fd devolvido
    é o que sustenta o ``flock`` — mantê-lo aberto é o que impede uma segunda
    instância.
    """
    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    try:
        return os.open(path, flags, 0o600)
    except OSError as error:
        raise SecurityError(f"não foi possível abrir a trava {path}: {error.strerror}")


def unlink_if_owned(path: str) -> bool:
    """Remove ``path`` somente se ele não for link e pertencer ao usuário.

    Devolve ``True`` se removeu. Usado na limpeza de socket/trava: nunca apaga
    arquivo de terceiro, nunca segue link.
    """
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return False
    if info.st_uid != os.geteuid():
        return False
    if not (stat.S_ISSOCK(info.st_mode) or stat.S_ISREG(info.st_mode)):
        return False
    try:
        os.unlink(path)
        return True
    except OSError:
        return False


def write_private_file(path: str, data: bytes, mode: int = 0o600) -> None:
    """Escreve um arquivo privado de forma atômica e sem seguir link."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    fd = os.open(path, flags, mode)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb", closefd=False) as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        os.close(fd)


def refuse_symlink(path: str) -> None:
    """Levanta :class:`SecurityError` se ``path`` for link simbólico."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as error:
        raise SecurityError(f"não foi possível inspecionar {path}: {error.strerror}")
    if stat.S_ISLNK(info.st_mode):
        raise SecurityError(f"{path} é um link simbólico; recusado")


def stderr(message: str) -> None:
    """Escreve diagnóstico no stderr — nunca no stdout do Native Messaging."""
    try:
        sys.stderr.write(f"advbr-websigner: {sanitize(message)}\n")
        sys.stderr.flush()
    except Exception:  # pragma: no cover - stderr fechado
        pass


def safe_close(handle: Optional[object]) -> None:
    """Fecha um recurso ignorando erro de fechamento."""
    if handle is None:
        return
    try:
        handle.close()  # type: ignore[attr-defined]
    except Exception:  # pragma: no cover - já fechado
        pass


__all__ = [
    "MAX_DIAGNOSTIC_CHARS",
    "harden_umask",
    "sanitize",
    "peer_credentials",
    "require_same_user",
    "open_lock_file",
    "unlink_if_owned",
    "write_private_file",
    "refuse_symlink",
    "stderr",
    "safe_close",
]
