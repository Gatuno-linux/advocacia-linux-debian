"""Cliente stdio: política de repetição conservadora e erro explicito."""

from __future__ import annotations

import json
import os
import socket
import struct
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import TempRuntime, frame  # noqa: E402

from advbr_websigner import client as client_module  # noqa: E402
from advbr_websigner import protocol  # noqa: E402


class FakeDaemon:
    """Socket AF_UNIX que conta conexões e responde o que for programado."""

    def __init__(self, behaviour: str = "echo") -> None:
        self.tmp = TempRuntime()
        self._saved = {}
        for key, value in self.tmp.env().items():
            self._saved[key] = os.environ.get(key)
            os.environ[key] = value
        from advbr_websigner.paths import ensure_runtime_dir, socket_path

        ensure_runtime_dir()
        self.path = socket_path()
        self.behaviour = behaviour
        self.connections = 0
        self.received: list = []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(8)
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        while not self.closed.is_set():
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.connections += 1
            if self.behaviour == "close":
                conn.close()
                continue
            if self.behaviour == "silent":
                self.silent_conns = getattr(self, "silent_conns", [])
                self.silent_conns.append(conn)
                continue
            if self.behaviour == "huge":
                conn.sendall(struct.pack("<I", 200 * 1024 * 1024))
                conn.close()
                continue
            try:
                header = conn.recv(4)
                if len(header) < 4:
                    conn.close()
                    continue
                (size,) = struct.unpack("<I", header)
                body = b""
                while len(body) < size:
                    chunk = conn.recv(size - len(body))
                    if not chunk:
                        break
                    body += chunk
                self.received.append(body)
                reply = json.dumps({"eco": json.loads(body).get("command")}).encode()
                conn.sendall(frame(reply))
            except OSError:
                pass
            finally:
                conn.close()

    def close(self) -> None:
        self.closed.set()
        try:
            self.server.close()
        except OSError:
            pass
        for conn in getattr(self, "silent_conns", []):
            try:
                conn.close()
            except OSError:
                pass
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.close()


class ClientPolicyTests(unittest.TestCase):
    def _client(self) -> object:
        return client_module.NativeClient(spawn=False)

    def test_resposta_repassada(self) -> None:
        daemon = FakeDaemon("echo")
        self.addCleanup(daemon.close)
        client = self._client()
        self.addCleanup(client.close)
        raw = client.request(b'{"command":"getVersion"}', idempotent=True)
        self.assertEqual(json.loads(raw), {"eco": "getVersion"})

    def test_comando_idempotente_tenta_duas_vezes(self) -> None:
        """Idempotente pode repetir — mas "nada entregue" é not_delivered.

        Antes a resposta era ``advbr_indeterminate`` mesmo quando nenhum byte
        tinha chegado ao daemon; com a correção de A2 o código reflete o fato
        observado: nada foi entregue, logo nada foi executado.
        """
        daemon = FakeDaemon("close")
        self.addCleanup(daemon.close)
        client = self._client()
        self.addCleanup(client.close)
        raw = client.request(b'{"command":"getVersion"}', idempotent=True)
        payload = json.loads(raw)
        # Duas saídas honestas, dependendo de a escrita ter entrado ou não no
        # buffer antes do fechamento: nada entregue (not_delivered) ou entrega
        # incerta (indeterminate). O que jamais pode acontecer é "sucesso".
        self.assertIn(
            payload["code"],
            (protocol.CODE_NOT_DELIVERED, protocol.CODE_INDETERMINATE),
        )
        self.assertGreaterEqual(daemon.connections, 1)
        self.assertLessEqual(daemon.connections, 2)

    def test_comando_nao_idempotente_tenta_uma_vez(self) -> None:
        """O teste que impede assinatura dupla: uma conexão, uma tentativa."""
        daemon = FakeDaemon("close")
        self.addCleanup(daemon.close)
        client = self._client()
        self.addCleanup(client.close)
        raw = client.request(b'{"command":"signData"}', idempotent=False)
        payload = json.loads(raw)
        # Se a escrita entrou no buffer antes do fechamento, a entrega é incerta
        # (indeterminate); se o par fechou antes, nada foi entregue. O que não
        # pode existir é segunda tentativa.
        self.assertIn(
            payload["code"],
            (protocol.CODE_INDETERMINATE, protocol.CODE_NOT_DELIVERED),
        )
        self.assertEqual(daemon.connections, 1)

    def test_sem_resposta_nao_repete_nao_idempotente(self) -> None:
        daemon = FakeDaemon("silent")
        self.addCleanup(daemon.close)
        client = self._client()
        self.addCleanup(client.close)
        original = client_module.RESPONSE_TIMEOUT
        client_module.RESPONSE_TIMEOUT = 0.3
        try:
            raw = client.request(b'{"command":"signData"}', idempotent=False)
        finally:
            client_module.RESPONSE_TIMEOUT = original
        self.assertEqual(json.loads(raw)["code"], protocol.CODE_INDETERMINATE)
        self.assertEqual(daemon.connections, 1)

    def test_resposta_excessiva_nao_repete(self) -> None:
        daemon = FakeDaemon("huge")
        self.addCleanup(daemon.close)
        client = self._client()
        self.addCleanup(client.close)
        raw = client.request(b'{"command":"signData"}', idempotent=False)
        # Resposta ilegível é entrega incerta ou nada entregue — nunca sucesso e
        # nunca repetição.
        self.assertIn(
            json.loads(raw)["code"],
            (protocol.CODE_INDETERMINATE, protocol.CODE_NOT_DELIVERED),
        )
        self.assertEqual(daemon.connections, 1)

    def test_credenciais_indisponiveis_recusam_no_cliente(self) -> None:
        from unittest import mock

        daemon = FakeDaemon("echo")
        self.addCleanup(daemon.close)
        client = self._client()
        self.addCleanup(client.close)
        with mock.patch.object(
            client_module, "peer_credentials", return_value=(-1, -1, -1)
        ):
            with self.assertRaises(OSError):
                client.connect()

    def test_daemon_ausente_vira_erro_explicito(self) -> None:
        tmp = TempRuntime()
        saved = {key: os.environ.get(key) for key in tmp.env()}
        try:
            os.environ.update(tmp.env())
            client = self._client()
            raw = client.request(b'{"command":"getVersion"}', idempotent=True)
            payload = json.loads(raw)
            self.assertEqual(payload["code"], protocol.CODE_NOT_DELIVERED)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            tmp.close()


class RunLoopTests(unittest.TestCase):
    """O laço stdio não pode escrever nada além de quadros no stdout."""

    def test_stdin_vazio_encerra_sem_saida(self) -> None:
        client = client_module.NativeClient(spawn=False)
        import io

        stdin = io.BytesIO(b"")
        stdout = io.BytesIO()
        original_in, original_out = sys.stdin, sys.stdout

        class FakeIn:
            buffer = stdin

        class FakeOut:
            buffer = stdout

        sys.stdin, sys.stdout = FakeIn(), FakeOut()
        try:
            code = client.run()
        finally:
            sys.stdin, sys.stdout = original_in, original_out
        self.assertEqual(code, 0)
        self.assertEqual(stdout.getvalue(), b"")

    def test_mensagem_invalida_gera_um_quadro_de_erro(self) -> None:
        client = client_module.NativeClient(spawn=False)
        import io

        stdin = io.BytesIO(frame(b"{nao e json}") + frame(b'{"command":"getVersion"}'))
        stdout = io.BytesIO()
        original_in, original_out = sys.stdin, sys.stdout

        class FakeIn:
            buffer = stdin

        class FakeOut:
            buffer = stdout

        sys.stdin, sys.stdout = FakeIn(), FakeOut()
        try:
            client.run()
        finally:
            sys.stdin, sys.stdout = original_in, original_out
        data = stdout.getvalue()
        (size,) = struct.unpack("<I", data[:4])
        payload = json.loads(data[4 : 4 + size])
        self.assertEqual(payload["code"], protocol.CODE_PROTOCOL)


class LauncherTests(unittest.TestCase):
    def test_launcher_encontrado(self) -> None:
        client = client_module.NativeClient()
        argv = client.launcher_argv()
        self.assertTrue(argv)
        # Um binário que embarca Python (AppImage) é recusado como intérprete:
        # relançá-lo abriria o editor em vez do daemon.
        self.assertTrue(os.path.basename(argv[0]).startswith("python"), argv[0])
        self.assertEqual(argv[0], client_module.python_executable())

    def test_interprete_que_embarca_python_e_recusado(self) -> None:
        saved = sys.executable
        sys.executable = "/tmp/editor-1.0.AppImage"
        try:
            chosen = client_module.python_executable()
        finally:
            sys.executable = saved
        self.assertNotEqual(chosen, "/tmp/editor-1.0.AppImage")
        self.assertTrue(os.path.basename(chosen).startswith("python"), chosen)

    def test_ambiente_do_daemon_nao_leva_carregador(self) -> None:
        os.environ["LD_LIBRARY_PATH"] = "/editor/lib"
        os.environ["LD_PRELOAD"] = "/editor/preload.so"
        self.addCleanup(os.environ.pop, "LD_LIBRARY_PATH", None)
        self.addCleanup(os.environ.pop, "LD_PRELOAD", None)
        env = client_module.clean_env()
        self.assertNotIn("LD_LIBRARY_PATH", env)
        self.assertNotIn("LD_PRELOAD", env)

    def test_pythonpath_do_pacote(self) -> None:
        self.assertTrue(os.path.isdir(os.path.join(client_module.package_parent(), "advbr_websigner")))


if __name__ == "__main__":
    unittest.main()
