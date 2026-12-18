"""Enquadramento Native Messaging: válido, vazio, truncado, excessivo, EOF."""

from __future__ import annotations

import io
import os
import socket
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import AdvBrTestCase, frame  # noqa: E402

from advbr_websigner import framing  # noqa: E402
from advbr_websigner.errors import (  # noqa: E402
    EmptyMessage,
    OversizedMessage,
    TruncatedBody,
    TruncatedHeader,
)


class ReadFrameTests(AdvBrTestCase):
    def test_mensagem_valida(self) -> None:
        stream = io.BytesIO(frame(b'{"command":"getVersion"}'))
        self.assertEqual(framing.read_frame(stream), b'{"command":"getVersion"}')

    def test_duas_mensagens_seguidas(self) -> None:
        stream = io.BytesIO(frame(b"a") + frame(b"bb"))
        self.assertEqual(framing.read_frame(stream), b"a")
        self.assertEqual(framing.read_frame(stream), b"bb")
        self.assertIsNone(framing.read_frame(stream))

    def test_fim_de_arquivo_limpo(self) -> None:
        self.assertIsNone(framing.read_frame(io.BytesIO(b"")))

    def test_cabecalho_truncado(self) -> None:
        with self.assertRaises(TruncatedHeader):
            framing.read_frame(io.BytesIO(b"\x05\x00"))

    def test_corpo_truncado(self) -> None:
        stream = io.BytesIO(struct.pack("<I", 10) + b"abc")
        with self.assertRaises(TruncatedBody):
            framing.read_frame(stream)

    def test_corpo_ausente(self) -> None:
        stream = io.BytesIO(struct.pack("<I", 4))
        with self.assertRaises(TruncatedBody):
            framing.read_frame(stream)

    def test_mensagem_vazia(self) -> None:
        with self.assertRaises(EmptyMessage):
            framing.read_frame(io.BytesIO(struct.pack("<I", 0)))

    def test_mensagem_excessiva(self) -> None:
        stream = io.BytesIO(struct.pack("<I", 100 * 1024 * 1024))
        with self.assertRaises(OversizedMessage):
            framing.read_frame(stream)

    def test_limite_configuravel_por_chamada(self) -> None:
        stream = io.BytesIO(frame(b"12345"))
        with self.assertRaises(OversizedMessage):
            framing.read_frame(stream, limit=4)

    def test_leitura_em_pedacos(self) -> None:
        """Stream que devolve menos bytes que o pedido não pode perder dados."""

        class Trickle(io.RawIOBase):
            def __init__(self, data: bytes) -> None:
                self._data = bytearray(data)

            def read(self, size: int = -1) -> bytes:  # type: ignore[override]
                if not self._data:
                    return b""
                take = min(size if size > 0 else 1, 1)
                chunk = bytes(self._data[:take])
                del self._data[:take]
                return chunk

        payload = b'{"command":"getInfo"}'
        self.assertEqual(framing.read_frame(Trickle(frame(payload))), payload)


class WriteFrameTests(AdvBrTestCase):
    def test_ida_e_volta(self) -> None:
        buffer = io.BytesIO()
        framing.write_frame(buffer, b"abc")
        buffer.seek(0)
        self.assertEqual(framing.read_frame(buffer), b"abc")

    def test_limite_de_saida(self) -> None:
        saved = framing.max_outbound
        framing.max_outbound = lambda: 3  # type: ignore[assignment]
        try:
            with self.assertRaises(OversizedMessage):
                framing.write_frame(io.BytesIO(), b"abcd")
        finally:
            framing.max_outbound = saved  # type: ignore[assignment]

    def test_encode_frame(self) -> None:
        self.assertEqual(framing.encode_frame(b"xy"), b"\x02\x00\x00\x00xy")


class SocketFrameTests(AdvBrTestCase):
    def setUp(self) -> None:
        self.left, self.right = socket.socketpair()

    def tearDown(self) -> None:
        self.left.close()
        self.right.close()

    def test_recv_frame(self) -> None:
        framing.send_frame(self.left, b'{"command":"getVersion"}')
        self.assertEqual(framing.recv_frame(self.right), b'{"command":"getVersion"}')

    def test_recv_frame_eof(self) -> None:
        self.left.close()
        self.assertIsNone(framing.recv_frame(self.right))

    def test_recv_frame_cabecalho_truncado(self) -> None:
        self.left.sendall(b"\x10")
        self.left.shutdown(socket.SHUT_WR)
        with self.assertRaises(TruncatedHeader):
            framing.recv_frame(self.right)

    def test_recv_frame_excessivo(self) -> None:
        self.left.sendall(struct.pack("<I", 999999))
        with self.assertRaises(OversizedMessage):
            framing.recv_frame(self.right, limit=1024)

    def test_recv_frame_vazio(self) -> None:
        self.left.sendall(struct.pack("<I", 0))
        with self.assertRaises(EmptyMessage):
            framing.recv_frame(self.right)


if __name__ == "__main__":
    unittest.main()
