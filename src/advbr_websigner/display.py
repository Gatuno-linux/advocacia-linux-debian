"""Display X dedicado: alocação, Xauthority privado e ciclo do Xwayland.

Três defeitos da auditoria vivem aqui:

* **#4** — ``pick_free_display()`` devolvia ``":79"`` quando todos estavam
  ocupados, e o daemon então reaproveitava o display de outro processo. Agora a
  alocação devolve ``None`` e o chamador falha com diagnóstico explícito;
* **#5** — o Xwayland subia com ``-ac``, ou seja, **sem controle de acesso**:
  qualquer processo local (de qualquer usuário) podia se conectar ao servidor
  onde o PIN é digitado. Agora cada sessão tem um ``Xauthority`` próprio, com
  cookie ``MIT-MAGIC-COOKIE-1`` de 16 bytes aleatórios, em arquivo ``0600``
  dentro do runtime privado, passado com ``-auth``;
* **#3** — o display era escolhido sem checar se pertencia a nós. Aqui a escolha
  marca o display como nosso (o lock ``/tmp/.X<n>-lock`` é criado pelo próprio
  servidor) e a limpeza só remove o que é nosso.

O ``-nolisten tcp`` foi verificado nesta estação: o Xwayland 24.1.15 sobe e
aceita a opção.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import signal
import stat
import struct
import subprocess
import time
from typing import Dict, List, Optional, Sequence

from .diag import get_logger
from .errors import DisplayUnavailable, SecurityError
from .security import unlink_if_owned, write_private_file

#: Faixa de displays reservada (mesma do wrapper original e da regra do Umbriel).
DEFAULT_RANGE = (70, 79)

#: Tamanho do cookie MIT-MAGIC-COOKIE-1.
COOKIE_BYTES = 16

FAMILY_WILD = 0xFFFF
AUTH_NAME = b"MIT-MAGIC-COOKIE-1"


def display_range() -> Sequence[int]:
    """Faixa configurável por ``ADVBR_DISPLAY_RANGE`` (formato ``70-79``)."""
    raw = os.environ.get("ADVBR_DISPLAY_RANGE", "").strip()
    if not raw or "-" not in raw:
        return range(DEFAULT_RANGE[0], DEFAULT_RANGE[1] + 1)
    try:
        first, last = (int(part) for part in raw.split("-", 1))
    except ValueError:
        return range(DEFAULT_RANGE[0], DEFAULT_RANGE[1] + 1)
    if not (1 <= first <= last <= 61000):
        return range(DEFAULT_RANGE[0], DEFAULT_RANGE[1] + 1)
    return range(first, last + 1)


def socket_for(number: int) -> str:
    return f"/tmp/.X11-unix/X{number}"


def lock_for(number: int) -> str:
    return f"/tmp/.X{number}-lock"


def claim_for(number: int) -> str:
    """Arquivo de reserva do display, ao lado do lock do servidor X.

    Fica no mesmo diretório do ``lock_for`` de propósito: quem redireciona o
    lock (teste, runtime alternativo) redireciona a reserva junto, sem deixar
    arquivo em ``/tmp`` real.
    """
    return os.path.join(os.path.dirname(lock_for(number)), f".X{number}-advbr-claim")


#: Reservas vivas neste processo: número do display -> descritor com ``flock``.
_claims: Dict[int, int] = {}


def _open_claim(path: str) -> int:
    flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise SecurityError("arquivo de reserva de display não é nosso")
    except BaseException:
        os.close(fd)
        raise
    return fd


def claim_display(number: int) -> bool:
    """Reserva o display de forma **atômica** para este processo.

    ``flock`` não bloqueante: dois daemons (ou dois testes simultâneos) não
    conseguem reservar o mesmo número. A reserva morre com o processo, então
    não existe reserva órfã a limpar à mão.
    """
    if number in _claims:
        return True
    try:
        fd = _open_claim(claim_for(number))
    except (OSError, SecurityError):
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _claims[number] = fd
    return True


def display_claim_held(number: int) -> bool:
    """``True`` se **outro** processo mantém reserva viva neste display."""
    if number in _claims:
        return False
    try:
        fd = _open_claim(claim_for(number))
    except (OSError, SecurityError):
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
        return False


def release_display(number: int) -> None:
    """Solta a reserva preservando o inode."""
    fd = _claims.pop(number, None)
    if fd is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)
    # Inode estável para não perder um flock adquirido por outro processo.


def lock_pid(number: int) -> Optional[int]:
    """PID que o servidor X registrou em ``/tmp/.X<n>-lock``, ou ``None``.

    Existir socket **não** prova que o servidor é nosso: outro processo pode ter
    aberto o display primeiro. O PID do lock é a prova que o X fornece.
    """
    flags = os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(lock_for(number), flags)
    except OSError:
        return None
    try:
        raw = os.read(fd, 32)
    except OSError:
        return None
    finally:
        os.close(fd)
    text = raw.split(b"\n", 1)[0].strip()
    return int(text) if text.isdigit() else None


def is_display_in_use(number: int) -> bool:
    """``True`` se o display tem socket, lock ou reserva viva de **outro** processo.

    A reserva deste processo não conta: quem acabou de alocar o display não
    deve ouvir que ele está ocupado.
    """
    if os.path.exists(socket_for(number)) or os.path.exists(lock_for(number)):
        return True
    return display_claim_held(number)


def allocate_display(candidates: Optional[Sequence[int]] = None) -> Optional[int]:
    """Primeiro display livre da faixa, ou ``None`` se **todos** estiverem em uso.

    Nunca devolve um display ocupado: era exatamente o defeito #4. A reserva é
    tomada aqui, de forma atômica, para que dois processos concorrentes não
    recebam o mesmo número entre a checagem e a subida do servidor.
    """
    for number in candidates if candidates is not None else display_range():
        if number in _claims or is_display_in_use(number):
            continue
        if claim_display(number):
            return number
    return None


def make_cookie() -> bytes:
    """16 bytes de ``os.urandom`` para o ``MIT-MAGIC-COOKIE-1``."""
    return os.urandom(COOKIE_BYTES)


def xauthority_record(display: str, cookie: bytes) -> bytes:
    """Registro binário do Xauthority (formato ``~/.Xauthority``).

    ``family = FamilyWild``, endereço vazio, número do display em ASCII e o
    cookie cru. É o mesmo conteúdo que ``xauth add :70 . <cookie>`` grava, sem
    depender do binário ``xauth``.
    """
    number = display.lstrip(":").encode("ascii", "strict")
    parts = [
        struct.pack(">H", FAMILY_WILD),
        struct.pack(">H", 0),  # endereço vazio
        struct.pack(">H", len(number)),
        number,
        struct.pack(">H", len(AUTH_NAME)),
        AUTH_NAME,
        struct.pack(">H", len(cookie)),
        cookie,
    ]
    return b"".join(parts)


def write_xauthority(path: str, display: str, cookie: Optional[bytes] = None) -> str:
    """Escreve o Xauthority privado e devolve o caminho.

    O arquivo fica em ``0600`` e é reescrito a cada sessão (cookie novo).
    O cookie **não** é registrado em log.
    """
    cookie = cookie or make_cookie()
    if len(cookie) != COOKIE_BYTES:
        raise SecurityError("cookie Xauthority com tamanho inesperado")
    write_private_file(path, xauthority_record(display, cookie), mode=0o600)
    return path


def xauthority_matches_with_xauth(path: str) -> Optional[bool]:
    """Confere o arquivo com ``xauth`` quando o binário existe.

    ``None`` quando não há ``xauth`` para conferir. Serve de contraprova
    independente do escritor em Python.
    """
    binary = shutil.which("xauth")
    if not binary:
        return None
    try:
        result = subprocess.run(
            [binary, "-f", path, "list"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=3,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode == 0 and "MIT-MAGIC-COOKIE-1" in (result.stdout or "")


class XwaylandSession:
    """Um Xwayland dedicado, com autorização X11 privada por sessão."""

    def __init__(
        self,
        display: int,
        runtime_dir: str,
        geometry: str = "340x170",
        binary: Optional[str] = None,
        start_timeout: float = 5.0,
    ) -> None:
        self.number = display
        self.display = f":{display}"
        self.runtime_dir = runtime_dir
        self.geometry = geometry
        self.binary = binary or shutil.which("Xwayland") or "Xwayland"
        self.start_timeout = start_timeout
        self.auth_path = os.path.join(runtime_dir, f"Xauthority-{display}")
        self.proc: Optional[subprocess.Popen] = None
        self._log = get_logger()

    # -- ciclo de vida --------------------------------------------------
    def argv(self) -> List[str]:
        return [
            self.binary,
            self.display,
            "-auth",
            self.auth_path,
            "-geometry",
            self.geometry,
            "-noreset",
            "-nolisten",
            "tcp",
        ]

    def start(self) -> "XwaylandSession":
        """Sobe o Xwayland e espera o socket ficar pronto.

        Levanta :class:`DisplayUnavailable` se o display estiver ocupado, se o
        binário não existir ou se o servidor morrer antes de atender.
        """
        if is_display_in_use(self.number):
            raise DisplayUnavailable(f"display {self.display} já está em uso")
        if not claim_display(self.number):
            raise DisplayUnavailable(
                f"display {self.display} foi reservado por outro processo"
            )
        if not os.path.isdir(self.runtime_dir):
            release_display(self.number)
            raise DisplayUnavailable("diretório de runtime privado ausente")
        if not shutil.which(self.binary) and not os.path.exists(self.binary):
            release_display(self.number)
            raise DisplayUnavailable("Xwayland não está instalado")

        try:
            write_xauthority(self.auth_path, self.display)
        except Exception:
            release_display(self.number)
            raise
        env = os.environ.copy()
        env.pop("XAUTHORITY", None)  # o servidor não usa o Xauthority do cliente
        try:
            self.proc = subprocess.Popen(
                self.argv(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
            )
        except OSError as error:
            self.stop()
            raise DisplayUnavailable(f"não foi possível executar Xwayland: {error.strerror}")

        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                code = self.proc.returncode
                self.stop()
                raise DisplayUnavailable(
                    f"Xwayland {self.display} terminou ao iniciar (código {code})"
                )
            if os.path.exists(socket_for(self.number)):
                # Socket no lugar não basta: o servidor pode ser de outro
                # processo que abriu o display primeiro. O lock traz o PID.
                owner = lock_pid(self.number)
                if owner == self.proc.pid:
                    return self
                if owner is not None and owner != self.proc.pid:
                    self.stop()
                    raise DisplayUnavailable(
                        f"display {self.display} pertence ao processo {owner}"
                    )
            time.sleep(0.05)
        self.stop()
        raise DisplayUnavailable(
            f"Xwayland {self.display} não abriu o socket em {self.start_timeout:.0f}s"
        )

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def client_env(self, base: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """Ambiente para os clientes X: display e cookie, nada mais."""
        env = dict(base if base is not None else os.environ)
        env["DISPLAY"] = self.display
        env["XAUTHORITY"] = self.auth_path
        return env

    def stop(self, grace: float = 1.5) -> None:
        """Encerra o servidor e remove o que é nosso.

        Não remove socket/lock de terceiro: ``unlink_if_owned`` recusa link e
        arquivo de outro uid, e o próprio Xwayland remove o que criou.
        """
        proc = self.proc
        self.proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=grace)
                except (subprocess.TimeoutExpired, OSError):
                    self._log.warn("Xwayland %s não encerrou após SIGKILL", self.display)
            except OSError:
                pass
        # Só o servidor X é autoridade sobre seu lock e socket.
        unlink_if_owned(self.auth_path)
        release_display(self.number)

    def __enter__(self) -> "XwaylandSession":
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.stop()


def terminate_process(proc: Optional[subprocess.Popen], grace: float = 2.0) -> None:
    """Encerra um subprocesso com escalonamento, sem deixar órfão nem descritor.

    Fechar os pipes aqui é o que evita o vazamento de descritores a cada troca de
    assinador: o ``Popen`` só fecha os pipes no coletor de lixo, e o daemon vive
    por horas trocando processos.
    """
    if proc is None:
        return
    try:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=grace)
                except (subprocess.TimeoutExpired, OSError):  # pragma: no cover
                    pass
            except OSError:
                pass
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except (OSError, ValueError):  # pragma: no cover - já fechado
                pass


def reap_process_group(pid: int) -> None:  # pragma: no cover - usado em emergência
    """Envia SIGKILL ao grupo de processos de ``pid``, se ele existir."""
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass


__all__ = [
    "DEFAULT_RANGE",
    "COOKIE_BYTES",
    "display_range",
    "socket_for",
    "lock_for",
    "is_display_in_use",
    "allocate_display",
    "make_cookie",
    "xauthority_record",
    "write_xauthority",
    "xauthority_matches_with_xauth",
    "XwaylandSession",
    "terminate_process",
    "reap_process_group",
]
