"""Infraestrutura compartilhada pelos testes.

Nada aqui toca no daemon de produção, no token ou em ``$HOME`` real: cada teste roda com ``XDG_RUNTIME_DIR``/``XDG_STATE_HOME``
próprios, em diretório temporário, e com um assinador sintético.

O ``DaemonHarness`` sobe o daemon **no processo do teste** (mesmo código, sem
``fork`` do launcher) e expõe um cliente de socket real — é o que permite testar
concorrência, limite de clientes, encerramento e vazamento de descritores sem
depender de ``sleep`` arbitrário.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from typing import Dict, List, Optional

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "src")
FIXTURES = os.path.join(REPO_ROOT, "tests", "fixtures")
FAKE_SIGNER = os.path.join(FIXTURES, "fake_signer.py")
LAUNCHER = os.path.join(REPO_ROOT, "bin", "advbr-websigner")
CTL = os.path.join(REPO_ROOT, "bin", "advbrctl")

if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)


#: Variáveis de ambiente que tornam o processo filho dependente do host errado.
#: Um ambiente que embarca o próprio Python exporta
#: ``LD_LIBRARY_PATH``; herdada pelo filho, ela faz o interpretador carregar
#: bibliotecas de outra árvore e o daemon morre antes de abrir o socket. Foi
#: exatamente o que aconteceu ao rodar ``unittest discover`` de dentro do
#: AppImage: 28 testes falharam sem nenhum defeito no produto. O código de
#: produção não depende disso (o Firefox não exporta essas variáveis), mas o
#: resultado da suíte não pode depender de quem a invoca.
UNSAFE_INHERITED = ("LD_LIBRARY_PATH", "LD_PRELOAD")


#: Intérprete para relançar o produto nos testes. ``sys.executable`` pode ser um
#: binário que embarca Python (AppImage), e aí o filho abriria o editor em vez do
#: daemon; nesse caso usamos o ``python3`` do PATH.
PYTHON = (
    sys.executable
    if os.path.basename(sys.executable or "").startswith("python")
    else (shutil.which("python3") or sys.executable)
)


def child_env(**overrides: str) -> Dict[str, str]:
    """Ambiente para processo filho, sem as variáveis que envenenam o runtime."""
    env = {key: value for key, value in os.environ.items() if key not in UNSAFE_INHERITED}
    env.update({key: value for key, value in overrides.items() if value is not None})
    return env


def frame(payload: bytes) -> bytes:
    """Enquadra ``payload`` no protocolo Native Messaging."""
    return struct.pack("<I", len(payload)) + payload


def unframe(data: bytes) -> bytes:
    """Extrai o corpo de um quadro completo."""
    (size,) = struct.unpack("<I", data[:4])
    return data[4 : 4 + size]


def jframe(obj: object) -> bytes:
    return frame(json.dumps(obj).encode("utf-8"))


@contextmanager
def temporary_env(**overrides: str):
    """Aplica variáveis de ambiente e restaura ao final."""
    saved = {key: os.environ.get(key) for key in overrides}
    os.environ.update({key: value for key, value in overrides.items() if value is not None})
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class TempRuntime:
    """Diretório temporário que se comporta como a sessão do usuário."""

    def __init__(self) -> None:
        self.root = tempfile.mkdtemp(prefix="advbr-test-")
        self.runtime = os.path.join(self.root, "run")
        self.state = os.path.join(self.root, "state")
        self.data = os.path.join(self.root, "data")
        self.config = os.path.join(self.root, "config")
        for path in (self.runtime, self.state, self.data, self.config):
            os.makedirs(path, mode=0o700, exist_ok=True)
        self.exec_log = os.path.join(self.root, "execucoes.log")

    def env(self, **extra: str) -> Dict[str, str]:
        base = {
            "XDG_RUNTIME_DIR": self.runtime,
            "XDG_STATE_HOME": self.state,
            "XDG_DATA_HOME": self.data,
            "XDG_CONFIG_HOME": self.config,
            "ADVBR_FAKE_LOG": self.exec_log,
            "ADVBR_LOG_LEVEL": "error",
            "PYTHONPATH": SRC_DIR,
        }
        base.update(extra)
        return base

    def executions(self) -> List[str]:
        try:
            with open(self.exec_log, "r", encoding="utf-8") as handle:
                return [line.strip() for line in handle if line.strip()]
        except FileNotFoundError:
            return []

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.02) -> bool:
    """Espera ``predicate`` ficar verdadeiro; devolve o resultado final."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class DaemonHarness:
    """Daemon real, socket real, assinador sintético."""

    def __init__(
        self,
        fake_env: Optional[Dict[str, str]] = None,
        idle_timeout: float = 600.0,
        no_firefox_grace: float = 600.0,
        suppress_ui: bool = True,
        backend_cmd: Optional[List[str]] = None,
    ) -> None:
        from advbr_websigner.daemon import WebSignerDaemon
        from advbr_websigner.paths import admin_socket_path, ensure_runtime_dir, socket_path

        self.tmp = TempRuntime()
        self.fake_env = fake_env or {}
        self._saved_env: Dict[str, Optional[str]] = {}
        for key, value in self.tmp.env(**self.fake_env).items():
            self._saved_env[key] = os.environ.get(key)
            os.environ[key] = value
        ensure_runtime_dir()
        self.socket_path = socket_path()
        self.admin_path = admin_socket_path()
        self.backend_cmd = backend_cmd or [PYTHON, FAKE_SIGNER]
        self.daemon = WebSignerDaemon(
            extra_args=[],
            backend_cmd=self.backend_cmd,
            idle_timeout=idle_timeout,
            no_firefox_grace=no_firefox_grace,
            suppress_ui=suppress_ui,
        )
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.socket_path)
        os.chmod(self.socket_path, 0o600)
        # Canal administrativo separado (M3): o teste usa o mesmo caminho que o
        # advbrctl de verdade usa.
        self.admin_server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            os.unlink(self.admin_path)
        except FileNotFoundError:
            pass
        self.admin_server.bind(self.admin_path)
        os.chmod(self.admin_path, 0o600)
        self.server.listen(8)
        self.admin_server.listen(8)
        self.server.setblocking(False)
        self.admin_server.setblocking(False)
        self._acceptor = threading.Thread(target=self._accept_loop, daemon=True)
        self._watchdog = threading.Thread(
            target=self.daemon.watchdog_loop, args=(self.server,), daemon=True
        )
        self.pids = PidTracker()
        self._closing = threading.Event()
        self._acceptor.start()
        self._watchdog.start()

    def _accept_loop(self) -> None:
        listeners = [(self.server, False), (self.admin_server, True)]
        while not self._closing.is_set():
            for listener, admin in listeners:
                try:
                    conn, _addr = listener.accept()
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    return
                if not self.daemon.clients.acquire():
                    conn.close()
                    continue
                threading.Thread(
                    target=self.daemon.serve_client,
                    args=(conn, (pid_of(conn), os.geteuid(), os.getegid()), admin),
                    daemon=True,
                ).start()
            time.sleep(0.01)

    # -- cliente --------------------------------------------------------
    def connect(self) -> socket.socket:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(10)
        sock.connect(self.socket_path)
        return sock

    def request(self, payload: object, timeout: float = 15.0) -> Optional[bytes]:
        self._track_pids()
        sock = self.connect()
        try:
            sock.sendall(jframe(payload))
            sock.settimeout(timeout)
            header = recv_exact(sock, 4)
            if header is None:
                return None
            (size,) = struct.unpack("<I", header)
            return recv_exact(sock, size)
        finally:
            sock.close()

    def control(self, action: str, timeout: float = 5.0) -> Optional[dict]:
        """Pergunta ao canal **administrativo** (o do navegador não administra)."""
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(10)
        try:
            sock.connect(self.admin_path)
            sock.sendall(jframe({"advbr_ctl": action}))
            sock.settimeout(timeout)
            header = recv_exact(sock, 4)
            if header is None:
                return None
            (size,) = struct.unpack("<I", header)
            raw = recv_exact(sock, size)
            return None if raw is None else json.loads(raw.decode("utf-8"))
        finally:
            sock.close()

    def _track_pids(self) -> None:
        for attribute in ("bg", "ui"):
            process = getattr(self.daemon, attribute, None)
            proc = getattr(process, "proc", None) if process is not None else None
            if proc is not None and proc.pid:
                self.pids.add(proc.pid)

    def execution_pids(self) -> List[int]:
        """PIDs dos assinadores que este harness lançou e ainda estão vivos."""
        return self.pids.alive()

    def executions(self) -> List[str]:
        return self.tmp.executions()

    def close(self) -> None:
        self._closing.set()
        try:
            self.daemon.shutdown()
        except Exception:
            pass
        for sock in (self.server, self.admin_server):
            try:
                sock.close()
            except OSError:
                pass
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.close()


def recv_exact(sock: socket.socket, size: int) -> Optional[bytes]:
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def pid_of(_conn) -> int:
    """PID do par, quando ``SO_PEERCRED`` está disponível no teste."""
    return os.getpid()


def run_launcher(
    runtime: TempRuntime,
    payloads: bytes,
    extra_env: Optional[Dict[str, str]] = None,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess:
    """Executa o lançador real como o Firefox faria, alimentando o stdin."""
    env = child_env()
    env.update(runtime.env(**(extra_env or {})))
    env.pop("ADVBR_FAKE_MODE", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [PYTHON, LAUNCHER],
        input=payloads,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        timeout=timeout,
        check=False,
    )


def process_alive(pid: int, started: Optional[float] = None) -> bool:
    """``True`` se o PID existe **e** é o mesmo processo (não reciclado).

    B1: comparar linha de comando em ``/proc`` dava falso positivo entre
    execuções concorrentes — dois testes rodando ao mesmo tempo veem o assinador
    um do outro. A identidade aqui é ``(pid, starttime)``: PID sozinho pode ser
    reaproveitado pelo kernel.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - outro dono
        return True
    if started is None:
        return True
    from advbr_websigner.lifecycle import process_start_time

    current = process_start_time(pid)
    return current is None or abs(current - started) < 0.01


class PidTracker:
    """Quem este teste criou, com instante de criação, para provar ausência de órfão."""

    def __init__(self) -> None:
        from advbr_websigner.lifecycle import process_start_time

        self._start = process_start_time
        self.entries: Dict[int, Optional[float]] = {}

    def add(self, pid: int) -> None:
        self.entries[pid] = self._start(pid)

    def alive(self) -> List[int]:
        return [pid for pid, started in self.entries.items() if process_alive(pid, started)]


def processes_for_session(token: str) -> List[int]:
    """PIDs de processos cujo ``environ`` contém ``token`` (identidade de sessão).

    O caminho temporário do teste entra em ``XDG_RUNTIME_DIR``/``ADVBR_FAKE_LOG``
    de cada processo daquela sessão. É isso — e não a linha de comando — que
    distingue duas execuções concorrentes do mesmo assinador sintético.
    """
    found: List[int] = []
    encoded = token.encode()
    try:
        entries = os.listdir("/proc")
    except OSError:  # pragma: no cover
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/environ", "rb") as handle:
                environ = handle.read()
        except OSError:
            continue
        if encoded in environ:
            found.append(int(entry))
    return found


def processes_matching(needle: str, exclude: Optional[List[str]] = None) -> List[int]:
    """PIDs cujo ``cmdline`` contém ``needle``.

    Mantido para inspeção manual. **Não** use como prova de ausência de órfão em
    execução concorrente: a linha de comando é igual entre sessões. Para isso
    existe :class:`PidTracker`, que acompanha os PIDs que o próprio teste criou.
    """
    found: List[int] = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                cmdline = handle.read()
        except OSError:
            continue
        if needle.encode() not in cmdline:
            continue
        if any((item.encode() in cmdline) for item in (exclude or [])):
            continue
        found.append(int(entry))
    return found


def open_fds() -> int:
    return len(os.listdir("/proc/self/fd"))


class AdvBrTestCase(unittest.TestCase):
    """Base com limpeza garantida do ambiente e dos processos."""

    def assertFrameIsError(self, raw: Optional[bytes], code: Optional[str] = None) -> dict:
        self.assertIsNotNone(raw, "esperava um quadro de erro, veio EOF")
        payload = json.loads(raw.decode("utf-8"))
        self.assertIn("error", payload)
        if code is not None:
            self.assertEqual(payload.get("code"), code, payload)
        return payload

    def assertNotSensitive(self, text: str) -> None:
        """Falha se o texto parecer conter CPF, PIN ou blob."""
        import re

        self.assertIsNone(re.search(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b", text), text)
        self.assertIsNone(re.search(r"[A-Za-z0-9+/=]{40,}", text), text)
        self.assertNotIn("pin=", text.lower())
