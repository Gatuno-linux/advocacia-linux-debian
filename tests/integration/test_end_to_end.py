"""Ponta a ponta pelo lançador real: stdin/stdout como o Firefox faz.

Prova, em processo separado:

* ``getVersion``/``getInfo`` respondem com o daemon recém-criado (partida fria);
* comando não idempotente sem resposta é entregue **uma única vez** ao assinador
  e o cliente recebe erro explícito (não há segunda assinatura);
* duas extensões simultâneas (dois processos do lançador) compartilham o daemon;
* fim de arquivo no stdin encerra com código 0, sem escrever nada no stdout.
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import (
    FAKE_SIGNER,
    PYTHON,
    LAUNCHER,
    TempRuntime,
    child_env,
    frame,
    jframe,
    wait_until,
)


def decode_all(data: bytes):
    messages = []
    offset = 0
    while offset + 4 <= len(data):
        (size,) = struct.unpack("<I", data[offset : offset + 4])
        offset += 4
        body = data[offset : offset + size]
        offset += size
        messages.append(json.loads(body))
    return messages


class EndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime = TempRuntime()
        self.addCleanup(self.runtime.close)
        self.procs = []

    def tearDown(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
                proc.wait(timeout=10)
        self._shutdown_daemon()

    def _socket_file(self) -> str:
        return os.path.join(
            self.runtime.runtime, f"advbr-websigner-{os.geteuid()}", "s.sock"
        )

    def _admin_file(self) -> str:
        return os.path.join(
            self.runtime.runtime, f"advbr-websigner-{os.geteuid()}", "ctl.sock"
        )

    def _shutdown_daemon(self) -> None:
        """Encerra o daemon que o lançador subiu — teste não deixa órfão."""
        import socket as _socket

        # M3: encerrar é administração — vai pelo canal administrativo. Pelo
        # socket do navegador o pedido é (corretamente) recusado.
        path = self._admin_file()
        for _ in range(50):
            sock = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            try:
                sock.settimeout(2)
                sock.connect(path)
                body = json.dumps({"advbr_ctl": "shutdown"}).encode()
                sock.sendall(struct.pack("<I", len(body)) + body)
                try:
                    sock.recv(4096)
                except OSError:
                    pass
            except OSError:
                return
            finally:
                sock.close()
            time.sleep(0.1)
            if not os.path.exists(path):
                return

    def _run(self, payloads: bytes, extra_env: dict = None, timeout: float = 60.0):
        env = child_env()
        env.update(self.runtime.env(), ADVBR_TEST_MODE="1")
        env["ADVBR_UI_MODE"] = "direct"
        env.update({k: v for k, v in (extra_env or {}).items() if v is not None})
        proc = subprocess.Popen(
            [PYTHON, LAUNCHER, f"--backend-cmd={PYTHON} {FAKE_SIGNER}"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
        self.procs.append(proc)
        out, err = proc.communicate(input=payloads, timeout=timeout)
        return proc, out, err

    def test_partida_fria_get_version(self) -> None:
        proc, out, err = self._run(jframe({"command": "getVersion"}))
        self.assertEqual(decode_all(out), [{"version": "9.9.9-fake"}])
        self.assertEqual(proc.returncode, 0, err.decode())

    def test_get_version_e_get_info_na_mesma_sessao(self) -> None:
        payload = jframe({"command": "getVersion"}) + jframe({"command": "getInfo"})
        proc, out, _err = self._run(payload)
        self.assertEqual(
            decode_all(out),
            [{"version": "9.9.9-fake"}, {"info": "fake"}],
        )
        self.assertEqual(proc.returncode, 0)

    def test_assinatura_sem_resposta_executa_uma_vez(self) -> None:
        """O defeito #1/#2/#3 do Codex, ponta a ponta."""
        proc, out, err = self._run(
            jframe({"command": "signData", "data": "sintetico"}),
            extra_env={"ADVBR_FAKE_MODE": "silent", "ADVBR_UI_TIMEOUT": "1"},
            timeout=120,
        )
        messages = decode_all(out)
        self.assertEqual(len(messages), 1, messages)
        self.assertEqual(messages[0]["code"], "advbr_indeterminate")
        executions = [item for item in self.runtime.executions() if item == "signData"]
        self.assertEqual(len(executions), 1, self.runtime.executions())
        self.assertEqual(proc.returncode, 0, err.decode())

    def test_duas_extensoes_simultaneas(self) -> None:
        env = child_env()
        env.update(self.runtime.env(), ADVBR_TEST_MODE="1")
        env["ADVBR_UI_MODE"] = "direct"
        procs = []
        for _ in range(2):
            procs.append(
                subprocess.Popen(
                    [PYTHON, LAUNCHER, f"--backend-cmd={PYTHON} {FAKE_SIGNER}"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    start_new_session=True,
                )
            )
            self.procs.append(procs[-1])
        results = []
        for proc in procs:
            out, err = proc.communicate(input=jframe({"command": "getVersion"}), timeout=60)
            results.append((decode_all(out), proc.returncode))
        for messages, code in results:
            self.assertEqual(messages, [{"version": "9.9.9-fake"}])
            self.assertEqual(code, 0)

    def test_eof_sem_mensagem_encerra_limpo(self) -> None:
        proc, out, _err = self._run(b"")
        self.assertEqual(out, b"")
        self.assertEqual(proc.returncode, 0)

    def test_mensagem_invalida_vira_erro_e_sessao_continua(self) -> None:
        payload = frame(b"{lixo") + jframe({"command": "getVersion"})
        proc, out, _err = self._run(payload)
        messages = decode_all(out)
        self.assertEqual(messages[0]["code"], "advbr_protocol")
        self.assertEqual(messages[1], {"version": "9.9.9-fake"})
        self.assertEqual(proc.returncode, 0)

    def test_cabecalho_truncado_encerra_com_codigo_1(self) -> None:
        proc, _out, _err = self._run(b"\x00\x01")
        self.assertEqual(proc.returncode, 1)

    def test_assinador_ausente_da_erro_explicito(self) -> None:
        env = child_env()
        env.update(self.runtime.env(), ADVBR_TEST_MODE="1")
        env["ADVBR_UI_MODE"] = "direct"
        proc = subprocess.Popen(
            [PYTHON, LAUNCHER, "--backend-cmd=/nao/existe/assinador"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
        self.procs.append(proc)
        out, _err = proc.communicate(input=jframe({"command": "signData"}), timeout=60)
        messages = decode_all(out)
        self.assertEqual(messages[0]["code"], "advbr_backend_missing")

    def test_stdout_so_tem_quadros(self) -> None:
        """Nenhum diagnóstico pode vazar para o stdout do Native Messaging."""
        proc, out, _err = self._run(
            jframe({"command": "getVersion"}) + jframe({"command": "signData"}),
            extra_env={"ADVBR_FAKE_MODE": "die"},
        )
        messages = decode_all(out)
        self.assertEqual(messages[0], {"version": "9.9.9-fake"})
        self.assertIn("code", messages[1])
        self.assertEqual(proc.returncode, 0)

    def test_daemon_permanece_entre_duas_execucoes_do_lancador(self) -> None:
        proc, out, _err = self._run(jframe({"command": "getVersion"}))
        self.assertEqual(decode_all(out), [{"version": "9.9.9-fake"}])
        socket_file = os.path.join(
            self.runtime.runtime, f"advbr-websigner-{os.geteuid()}", "s.sock"
        ).replace(os.sep, "/")
        self.assertTrue(wait_until(lambda: os.path.exists(socket_file), timeout=5))
        started = time.monotonic()
        proc2, out2, _err2 = self._run(jframe({"command": "getVersion"}))
        elapsed = time.monotonic() - started
        self.assertEqual(decode_all(out2), [{"version": "9.9.9-fake"}])
        self.assertLess(elapsed, 10, "a segunda execução demorou demais")
        self.assertEqual(proc2.returncode, 0)


if __name__ == "__main__":
    unittest.main()
