"""Lado stdio: o processo que o Firefox executa como Native Messaging host.

Regras que o wrapper original violava e que aqui são estruturais:

* **stdout é sagrado** — só recebe quadros Native Messaging respondidos pelo
  daemon. Todo diagnóstico vai para stderr (item 9 da auditoria).
* **repetição só do que é idempotente** — o original tentava duas vezes em
  ``run_client`` e mais outra em ``handle_request``; a combinação podia assinar
  duas vezes. Aqui há **uma** tentativa para comando não idempotente, e a
  segunda tentativa existe apenas quando nada foi escrito no socket
  (``DeliveryState.NOT_SENT``) **e** o comando está na lista de idempotentes.
* **resultado indeterminado é devolvido como erro** — assim o navegador sabe que
  precisa de nova ação explícita, em vez de receber silêncio (item 18).
* **fim de arquivo limpo** encerra o processo com código 0, sem mensagem.

O processo do navegador nunca abre interface: quem abre é o daemon.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from typing import List, Optional

from . import __version__, protocol
from .channel import DeliveryState, ResponseTimeout, read_frame_fd, write_frame_fd
from .diag import get_logger
from .errors import FramingError, ProtocolError
from .errors import OversizedMessage
from .framing import max_outbound, read_frame, write_frame
from .paths import runtime_dir, socket_path
from .security import peer_credentials

#: Variáveis de carregamento dinâmico que não devem seguir para o daemon nem
#: para o assinador (ver ``backend.UNSAFE_INHERITED``).
UNSAFE_INHERITED = ("LD_LIBRARY_PATH", "LD_PRELOAD", "LD_AUDIT")


def python_executable() -> str:
    """Intérprete confiável para relançar o próprio pacote.

    ``sys.executable`` pode apontar para um binário que **embarca** Python
    (um empacotado de editor ou IDE). Relançá-lo abriria o aplicativo hospedeiro
    em vez do daemon — foi o que aconteceu ao rodar a suíte de dentro de um
    pacote assim. Nesse caso vale o ``python3`` do PATH.
    """
    candidate = sys.executable or ""
    if os.path.basename(candidate).startswith("python"):
        return candidate
    return shutil.which("python3") or candidate or "python3"


def clean_env() -> "dict[str, str]":
    """Cópia de ``os.environ`` sem as variáveis de carregamento dinâmico."""
    return {key: value for key, value in os.environ.items() if key not in UNSAFE_INHERITED}


#: Bootstrap usado quando não há script lançador identificável.
BOOTSTRAP = "from advbr_websigner.cli import main; raise SystemExit(main())"

#: Prazo para o daemon aparecer (ele sobe sem esperar o assinador).
SPAWN_TIMEOUT = 8.0

#: Prazo de espera de resposta no lado do navegador, com folga sobre o daemon.
RESPONSE_TIMEOUT = 900.0


def package_parent() -> str:
    """Diretório que precisa estar no ``PYTHONPATH`` do daemon."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NativeClient:
    """Cliente do daemon, com política de repetição conservadora."""

    def __init__(
        self,
        extra_args: Optional[List[str]] = None,
        spawn: bool = True,
        component: str = "websigner",
    ) -> None:
        self.extra_args = list(extra_args or [])
        self.spawn = spawn
        self.component = (component or "websigner").strip().lower()
        self.conn: Optional[socket.socket] = None
        self._log = get_logger()

    # -- conexão --------------------------------------------------------
    def launcher_argv(self) -> List[str]:
        env_launcher = os.environ.get("ADVBR_LAUNCHER", "").strip()
        candidates = [env_launcher] if env_launcher else []
        argv0 = sys.argv[0] if sys.argv and sys.argv[0] else ""
        if argv0 and os.path.isfile(argv0):
            candidates.append(os.path.abspath(argv0))
        for candidate in candidates:
            if candidate and os.path.isfile(candidate):
                return [python_executable(), candidate]
        found = shutil.which("advbr-websigner")
        if found:
            return [python_executable(), found]
        return [python_executable(), "-c", BOOTSTRAP]

    def spawn_daemon(self) -> None:
        argv = self.launcher_argv() + ["--daemon", f"--component={self.component}", *self.extra_args]
        env = clean_env()
        parent = package_parent()
        current = env.get("PYTHONPATH", "")
        if parent not in current.split(":"):
            env["PYTHONPATH"] = parent + (":" + current if current else "")
        try:
            subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as error:
            self._log.error("não foi possível iniciar o daemon: %s", error)

    def connect(self, timeout: float = SPAWN_TIMEOUT) -> socket.socket:
        """Conecta ao daemon, iniciando-o uma vez se preciso.

        Nunca envia nada: é seguro repetir apenas a conexão.
        """
        path = socket_path(self.component)
        self._check_runtime()

        def _try() -> socket.socket:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.settimeout(timeout)
                sock.connect(path)
                sock.settimeout(None)
                # M3: o cliente também confere quem está do outro lado. O socket
                # 0600 já barra outro usuário, mas um processo do mesmo uid num
                # diretório forjado não seria barrado sem esta checagem.
                _pid, uid, _gid = peer_credentials(sock)
                # Falha fechada nos dois sentidos: credencial indisponível
                # (-1) não é aceita como se fosse o próprio usuário.
                if uid == -1 or uid != os.geteuid():
                    raise OSError(f"servidor de uid {uid} recusado")
                return sock
            except OSError:
                sock.close()  # nunca deixar descritor pendurado em falha de conexão
                raise

        try:
            return _try()
        except OSError:
            if not self.spawn:
                raise
        self.spawn_daemon()
        deadline = time.monotonic() + timeout
        last_error: Optional[OSError] = None
        while time.monotonic() < deadline:
            try:
                return _try()
            except OSError as error:
                last_error = error
                time.sleep(0.05)
        raise last_error or OSError("daemon não apareceu")

    def _check_runtime(self) -> None:
        """Recusa runtime que não é nosso ou que está aberto demais (M3).

        Antes, o cliente conectava em qualquer caminho existente — inclusive no
        fallback ``/tmp`` criado por outro processo. Agora o diretório precisa
        ser do usuário, sem bits de grupo/outros, e o caminho não pode ser link.
        """
        directory = runtime_dir()
        if not os.path.isdir(directory):
            return
        if os.path.islink(directory):
            raise OSError(f"runtime é link simbólico: {directory}")
        info = os.stat(directory)
        if info.st_uid != os.geteuid():
            raise OSError(f"runtime pertence a uid {info.st_uid}")
        if info.st_mode & 0o077:
            raise OSError(f"runtime com permissões abertas: {oct(info.st_mode & 0o777)}")

    def close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            except OSError:
                pass
            self.conn = None

    # -- requisição -----------------------------------------------------
    def request(self, raw: bytes, idempotent: bool) -> Optional[bytes]:
        """Envia ``raw`` e devolve a resposta, ou um erro explícito.

        ``None`` só quando o protocolo pediu para encerrar (fim de arquivo).
        """
        attempts = 2 if idempotent else 1
        for attempt in range(1, attempts + 1):
            if self.conn is None:
                try:
                    self.conn = self.connect()
                except OSError as error:
                    self._log.error("sem conexão com o daemon: %s", error)
                    if attempt >= attempts:
                        return protocol.error_frame(
                            protocol.CODE_NOT_DELIVERED, "daemon indisponível"
                        )
                    continue
            state = write_frame_fd(self.conn.fileno(), raw)
            if state is DeliveryState.NOT_SENT:
                self._log.warn("nada enviado; reconectando (tentativa %d)", attempt)
                self.close()
                if attempt >= attempts:
                    return protocol.error_frame(
                        protocol.CODE_NOT_DELIVERED, "entrega não iniciada"
                    )
                continue
            if state is DeliveryState.PARTIAL and idempotent:
                self.close()
                if attempt >= attempts:
                    return protocol.error_frame(
                        protocol.CODE_INDETERMINATE, "envio parcial"
                    )
                continue
            if state is DeliveryState.PARTIAL:
                # Não idempotente com envio parcial: não repetir.
                self._log.error("envio parcial de comando não idempotente; não repetindo")
                self.close()
                return protocol.error_frame(
                    protocol.CODE_INDETERMINATE, "envio parcial"
                )
            try:
                return read_frame_fd(self.conn.fileno(), RESPONSE_TIMEOUT)
            except ResponseTimeout as error:
                self._log.error("daemon não respondeu: %s", error)
                self.close()
                if idempotent and attempt < attempts:
                    continue
                return protocol.error_frame(protocol.CODE_INDETERMINATE, "sem resposta do daemon")
            except FramingError as error:
                self._log.error("resposta inválida do daemon: %s", error)
                self.close()
                return protocol.error_frame(protocol.CODE_INDETERMINATE, "resposta inválida")
        return protocol.error_frame(protocol.CODE_NOT_DELIVERED)

    # -- laço principal -------------------------------------------------
    def run(self) -> int:
        stdin = sys.stdin.buffer
        stdout = sys.stdout.buffer
        try:
            while True:
                try:
                    raw = read_frame(stdin)
                except FramingError as error:
                    self._log.warn("mensagem do navegador recusada: %s", error)
                    # Erro de enquadramento não tem como virar resposta útil:
                    # o fluxo está fora de sincronia. Encerra com diagnóstico.
                    return 1
                if raw is None:
                    return 0
                if _has_control_key(raw):
                    # M3: o navegador não administra o daemon. Nem chega ao
                    # socket: a mensagem morre aqui, com erro explícito.
                    self._log.warn("mensagem administrativa recusada no canal do navegador")
                    try:
                        write_frame(
                            stdout,
                            protocol.error_frame(
                                protocol.CODE_PROTOCOL,
                                "mensagem administrativa não é aceita pelo canal do navegador",
                            ),
                        )
                    except OversizedMessage:  # pragma: no cover
                        pass
                    continue
                try:
                    command = protocol.classify(raw)
                except ProtocolError as error:
                    self._log.warn("mensagem inválida do navegador: %s", error)
                    write_frame(stdout, protocol.error_frame(protocol.CODE_PROTOCOL, str(error)))
                    continue
                response = self.request(raw, command.idempotent)
                if response is None:
                    return 0
                if len(response) > max_outbound():
                    self._log.error(
                        "resposta de %d bytes excede o limite do navegador", len(response)
                    )
                    response = protocol.error_frame(
                        protocol.CODE_PROTOCOL,
                        "resposta acima do limite do Native Messaging do navegador",
                    )
                write_frame(stdout, response)
        except BrokenPipeError:
            self._log.debug("stdout do navegador fechou")
            return 0
        finally:
            self.close()


def _has_control_key(raw: bytes) -> bool:
    """``True`` se o corpo JSON traz ``advbr_ctl`` (mensagem administrativa)."""
    try:
        value = json.loads(raw.decode("utf-8"))
    except Exception:
        return False
    return isinstance(value, dict) and "advbr_ctl" in value


def main(argv: Optional[List[str]] = None) -> int:
    """Ponto de entrada do lado stdio."""
    from .cli import filter_browser_arguments

    args = filter_browser_arguments(list(sys.argv[1:] if argv is None else argv))
    spawn = True
    component = "websigner"
    extra: List[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--no-spawn":
            spawn = False
        elif arg.startswith("--component="):
            component = arg.split("=", 1)[1].strip() or "websigner"
        elif arg == "--version":
            sys.stdout.write(f"advbr-websigner {__version__}\n")
            return 0
        elif arg in ("--daemon",):
            raise SystemExit("--daemon deve ser tratado antes do cliente")
        else:
            extra.append(arg)
        index += 1
    return NativeClient(extra_args=extra, spawn=spawn, component=component).run()


__all__ = ["NativeClient", "main", "package_parent", "SPAWN_TIMEOUT"]
