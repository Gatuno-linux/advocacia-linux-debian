"""Canal com o assinador: entrega, prazo, prorrogação e morte do processo."""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import FAKE_SIGNER, PYTHON, AdvBrTestCase, frame  # noqa: E402

from advbr_websigner import channel  # noqa: E402
from advbr_websigner.errors import BackendIndeterminate, FramingError  # noqa: E402


class WriteReadTests(AdvBrTestCase):
    def setUp(self) -> None:
        self.left, self.right = socket.socketpair()

    def tearDown(self) -> None:
        for sock in (self.left, self.right):
            try:
                sock.close()
            except OSError:
                pass

    def test_quadro_completo(self) -> None:
        state = channel.write_frame_fd(self.left.fileno(), b'{"command":"getVersion"}')
        self.assertEqual(state, channel.DeliveryState.SENT)
        body = channel.read_frame_fd(self.right.fileno(), timeout=2)
        self.assertEqual(body, b'{"command":"getVersion"}')

    def test_par_fechado_antes_do_envio(self) -> None:
        self.right.close()
        state = channel.write_frame_fd(self.left.fileno(), b"x" * 10)
        self.assertIn(state, (channel.DeliveryState.NOT_SENT, channel.DeliveryState.PARTIAL))

    def test_sem_resposta_estoura_prazo(self) -> None:
        with self.assertRaises(channel.ResponseTimeout):
            channel.read_frame_fd(self.right.fileno(), timeout=0.2)

    def test_prorrogacao_enquanto_ha_interacao(self) -> None:
        """Espera humana não pode virar 'sem resposta'."""

        def writer() -> None:
            time.sleep(0.35)
            self.left.sendall(frame(b'{"ok":true}'))

        threading.Thread(target=writer, daemon=True).start()
        grants = {"n": 0}

        def extend() -> float:
            grants["n"] += 1
            return 0.5

        body = channel.read_frame_fd(self.right.fileno(), timeout=0.1, extend=extend)
        self.assertEqual(json.loads(body), {"ok": True})
        self.assertGreaterEqual(grants["n"], 1)

    def test_sem_prorrogacao_porque_nao_ha_dialogo(self) -> None:
        with self.assertRaises(channel.ResponseTimeout):
            channel.read_frame_fd(self.right.fileno(), timeout=0.1, extend=lambda: None)

    def test_resposta_excessiva(self) -> None:
        self.left.sendall(struct.pack("<I", 200 * 1024 * 1024))
        with self.assertRaises(FramingError):
            channel.read_frame_fd(self.right.fileno(), timeout=2)

    def test_resposta_truncada(self) -> None:
        self.left.sendall(struct.pack("<I", 10) + b"abc")
        self.left.shutdown(socket.SHUT_WR)
        with self.assertRaises(channel.ResponseTimeout):
            channel.read_frame_fd(self.right.fileno(), timeout=2)


class SignerProcessTests(AdvBrTestCase):
    """Processo sintético real, sem token."""

    def setUp(self) -> None:
        self.dir = os.path.join("/tmp", f"advbr-chan-{os.getpid()}-{time.monotonic_ns()}")
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self.log = os.path.join(self.dir, "exec.log")

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def _process(self, mode: str = "normal") -> channel.SignerProcess:
        from advbr_websigner.daemon import _FixedBackend

        os.environ["ADVBR_FAKE_LOG"] = self.log
        os.environ["ADVBR_FAKE_MODE"] = mode
        self.addCleanup(os.environ.pop, "ADVBR_FAKE_MODE", None)
        self.addCleanup(os.environ.pop, "ADVBR_FAKE_LOG", None)
        backend = _FixedBackend([PYTHON, FAKE_SIGNER])
        return channel.SignerProcess(backend)

    def test_assinador_nao_herda_carregador_dinamico(self) -> None:
        os.environ["LD_LIBRARY_PATH"] = "/nao/deve/chegar/no/assinador"
        self.addCleanup(os.environ.pop, "LD_LIBRARY_PATH", None)
        process = self._process()
        try:
            response = json.loads(process.request(b'{"command":"getEnv"}', timeout=5))
        finally:
            process.close()
        self.assertNotIn("LD_LIBRARY_PATH", response["env"])

    def test_requisicao_normal(self) -> None:
        process = self._process()
        try:
            response = process.request(b'{"command":"getVersion"}', timeout=5)
            self.assertEqual(json.loads(response)["version"], "9.9.9-fake")
            self.assertEqual(process.delivery, channel.DeliveryState.SENT)
        finally:
            process.close()

    def test_processo_morto_apos_entrega(self) -> None:
        process = self._process(mode="die")
        try:
            process.send(b'{"command":"signData"}')
            with self.assertRaises((channel.ResponseTimeout, BackendIndeterminate)):
                process.receive(2)
        finally:
            process.close()

    def test_entrega_registrada_uma_vez(self) -> None:
        process = self._process()
        try:
            process.send(b'{"command":"getInfo"}')
            process.receive(5)
        finally:
            process.close()
        with open(self.log, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read().split(), ["getInfo"])

    def test_encerramento_sem_orfao(self) -> None:
        process = self._process()
        proc = process.ensure()
        pid = proc.pid
        process.close()
        time.sleep(0.2)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)


if __name__ == "__main__":
    unittest.main()
