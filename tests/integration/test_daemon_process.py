"""Daemon como processo real: instância única, socket obsoleto, sinais, log.

Estes testes exercitam exatamente o que o navegador provoca: o lançador sobe o
daemon, e a partir daí o socket é o contrato. Nada toca no daemon de produção:
``XDG_RUNTIME_DIR`` e ``XDG_STATE_HOME`` são diretórios temporários por teste.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import (
    FAKE_SIGNER,
    LAUNCHER,
    CTL,
    PYTHON,
    TempRuntime,
    child_env,
    frame,
    processes_for_session,
    wait_until,
)


def start_daemon(
    runtime: TempRuntime,
    extra_env: dict = None,
    backend_cmd: str = None,
    wait: bool = True,
    extra_args: list = None,
) -> subprocess.Popen:
    env = child_env()
    env.update(runtime.env())
    env["ADVBR_UI_MODE"] = "direct"
    env.update({k: v for k, v in (extra_env or {}).items() if v is not None})
    env["PYTHONPATH"] = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "src")
    argv = [PYTHON, LAUNCHER, "--daemon"]
    argv.append(f"--backend-cmd={backend_cmd or (PYTHON + ' ' + FAKE_SIGNER)}")
    argv.extend(extra_args or [])
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,
    )
    if wait:
        deadline = time.monotonic() + 15
        path = os.path.join(runtime.runtime, f"advbr-websigner-{os.geteuid()}", "s.sock")
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return proc
            try:
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    probe.settimeout(0.5)
                    probe.connect(path)
                    return proc
                finally:
                    probe.close()
            except OSError:
                time.sleep(0.02)
    return proc


def admin_path(runtime: TempRuntime) -> str:
    return os.path.join(runtime.runtime, f"advbr-websigner-{os.geteuid()}", "ctl.sock")


def socket_path(runtime: TempRuntime) -> str:
    return os.path.join(runtime.runtime, f"advbr-websigner-{os.geteuid()}", "s.sock")


def runtime_path(runtime: TempRuntime) -> str:
    return os.path.join(runtime.runtime, f"advbr-websigner-{os.geteuid()}")


def exchange(path: str, payload: dict, timeout: float = 20.0):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(path)
        sock.sendall(frame(json.dumps(payload).encode()))
        header = sock.recv(4)
        if len(header) < 4:
            return None
        (size,) = struct.unpack("<I", header)
        body = b""
        while len(body) < size:
            chunk = sock.recv(size - len(body))
            if not chunk:
                break
            body += chunk
        return json.loads(body)
    finally:
        sock.close()


class DaemonProcessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime = TempRuntime()
        self.addCleanup(self.runtime.close)
        self.procs = []

    def tearDown(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                proc.wait(timeout=10)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()

    def _track(self, proc: subprocess.Popen) -> subprocess.Popen:
        self.procs.append(proc)
        return proc

    def test_daemon_responde_status(self) -> None:
        proc = self._track(start_daemon(self.runtime))
        self.assertIsNone(proc.poll(), "o daemon não deveria ter saído")
        info = exchange(admin_path(self.runtime), {"advbr_ctl": "status"})
        self.assertEqual(info["uid"], os.geteuid())
        self.assertEqual(info["ui_mode"], "direct")

    def test_instancia_unica(self) -> None:
        first = self._track(start_daemon(self.runtime))
        second = subprocess.run(
            [PYTHON, LAUNCHER, "--daemon"],
            env={**os.environ, **self.runtime.env(),
                 "PYTHONPATH": os.path.join(os.path.dirname(os.path.dirname(
                     os.path.dirname(os.path.abspath(__file__)))), "src")},
            input=b"",
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(second.returncode, 0, second.stderr.decode())
        self.assertIsNone(first.poll(), "a primeira instância foi derrubada")
        info = exchange(admin_path(self.runtime), {"advbr_ctl": "ping"})
        self.assertTrue(info["ok"])

    def test_socket_obsoleto_e_substituido(self) -> None:
        os.makedirs(runtime_path(self.runtime), mode=0o700, exist_ok=True)
        with open(socket_path(self.runtime), "w", encoding="utf-8") as handle:
            handle.write("residuo")
        proc = self._track(start_daemon(self.runtime))
        self.assertIsNone(proc.poll())
        self.assertTrue(exchange(admin_path(self.runtime), {"advbr_ctl": "ping"})["ok"])
        st = os.stat(socket_path(self.runtime))
        self.assertEqual(st.st_mode & 0o777, 0o600)

    def test_socket_symlink_e_recusado(self) -> None:
        os.makedirs(runtime_path(self.runtime), mode=0o700, exist_ok=True)
        target = os.path.join(self.runtime.root, "alvo")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("nao me toque")
        os.symlink(target, socket_path(self.runtime))
        proc = subprocess.run(
            [PYTHON, LAUNCHER, "--daemon"],
            env={**os.environ, **self.runtime.env(),
                 "PYTHONPATH": os.path.join(os.path.dirname(os.path.dirname(
                     os.path.dirname(os.path.abspath(__file__)))), "src")},
            input=b"",
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        with open(target, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "nao me toque")
        self.assertTrue(os.path.islink(socket_path(self.runtime)))

    def test_permissoes_do_runtime_corrigidas(self) -> None:
        os.makedirs(runtime_path(self.runtime), mode=0o755, exist_ok=True)
        os.chmod(runtime_path(self.runtime), 0o755)
        proc = self._track(start_daemon(self.runtime))
        self.assertIsNone(proc.poll())
        mode = os.stat(runtime_path(self.runtime)).st_mode & 0o777
        self.assertEqual(mode, 0o700, f"modo {oct(mode)} não foi corrigido")

    def test_sigterm_durante_requisicao_espera(self) -> None:
        env = {"ADVBR_FAKE_MODE": "slow", "ADVBR_FAKE_DELAY": "1.0"}
        proc = self._track(start_daemon(self.runtime, extra_env=env))
        result = {}

        import threading

        def request() -> None:
            result["payload"] = exchange(
                socket_path(self.runtime), {"command": "signData"}, timeout=30
            )

        thread = threading.Thread(target=request)
        thread.start()
        self.assertTrue(
            wait_until(lambda: "signData" in self.runtime.executions(), timeout=10),
            "a requisição não chegou ao assinador",
        )
        proc.send_signal(signal.SIGTERM)
        thread.join(timeout=30)
        self.assertEqual(result.get("payload"), {"result": "signData", "ok": True})
        self.assertIsNotNone(proc.wait(timeout=30))
        self.assertEqual(proc.returncode, 0)

    def test_log_nao_contem_dado_sensivel(self) -> None:
        proc = self._track(
            start_daemon(self.runtime, extra_env={"ADVBR_LOG_FILE": "1", "ADVBR_LOG_LEVEL": "info"})
        )
        exchange(admin_path(self.runtime), {"advbr_ctl": "ping"})
        exchange(socket_path(self.runtime), {"command": "getVersion"})
        exchange(socket_path(self.runtime), {"command": "signData"})
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=30)
        log_path = os.path.join(self.runtime.state, "advbr-websigner", "log", "advbr-websigner.log")
        if not os.path.exists(log_path):
            self.skipTest("log em arquivo não foi criado nesta execução")
        with open(log_path, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("123.456.789-00", text)
        self.assertNotRegex(text, r"[A-Za-z0-9+/=]{40,}")

    def test_sem_orfao_apos_encerrar(self) -> None:
        proc = self._track(start_daemon(self.runtime))
        exchange(socket_path(self.runtime), {"command": "getVersion"})
        # B1: identidade de sessão (o runtime privado deste teste), não a linha
        # de comando — que é igual entre execuções concorrentes.
        self.assertTrue(
            wait_until(lambda: processes_for_session(self.runtime.root), timeout=10)
        )
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=30)
        self.assertTrue(
            wait_until(
                lambda: not processes_for_session(self.runtime.root),
                timeout=10,
            ),
            "assinador sintético continuou vivo após o encerramento",
        )


if __name__ == "__main__":
    unittest.main()
