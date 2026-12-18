"""Classificação de comandos: idempotência, JSON inválido e tipo inesperado."""

from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import AdvBrTestCase  # noqa: E402

from advbr_websigner import protocol  # noqa: E402
from advbr_websigner.errors import ProtocolError  # noqa: E402


class ClassifyTests(AdvBrTestCase):
    def test_get_version_nao_usa_ui_e_e_idempotente(self) -> None:
        command = protocol.classify(b'{"command":"getVersion"}')
        self.assertFalse(command.uses_ui)
        self.assertTrue(command.idempotent)

    def test_get_info_nao_usa_ui(self) -> None:
        self.assertFalse(protocol.classify(b'{"command":"getInfo"}').uses_ui)

    def test_assinatura_usa_ui_e_nao_e_idempotente(self) -> None:
        command = protocol.classify(b'{"command":"signData","data":"x"}')
        self.assertTrue(command.uses_ui)
        self.assertFalse(command.idempotent)

    def test_listar_certificados_nao_e_idempotente(self) -> None:
        """Pode pedir PIN: não pode ser repetido sozinho."""
        self.assertFalse(protocol.classify(b'{"command":"listCertificates"}').idempotent)

    def test_json_invalido(self) -> None:
        with self.assertRaises(ProtocolError):
            protocol.classify(b"{nao e json}")

    def test_json_que_nao_e_objeto(self) -> None:
        with self.assertRaises(ProtocolError):
            protocol.classify(b"[1,2,3]")

    def test_json_string(self) -> None:
        with self.assertRaises(ProtocolError):
            protocol.classify(json.dumps("getVersion").encode())

    def test_command_ausente(self) -> None:
        with self.assertRaises(ProtocolError):
            protocol.classify(b'{"foo":"bar"}')

    def test_command_nao_texto(self) -> None:
        with self.assertRaises(ProtocolError):
            protocol.classify(b'{"command":42}')

    def test_command_vazio(self) -> None:
        with self.assertRaises(ProtocolError):
            protocol.classify(b'{"command":"   "}')

    def test_corpo_vazio(self) -> None:
        with self.assertRaises(ProtocolError):
            protocol.classify(b"")

    def test_utf8_invalido(self) -> None:
        with self.assertRaises(ProtocolError):
            protocol.classify(b'{"command":"get\xffVersion"}')


class ErrorFrameTests(AdvBrTestCase):
    def test_estrutura(self) -> None:
        payload = json.loads(protocol.error_frame(protocol.CODE_INDETERMINATE).decode())
        self.assertEqual(payload["code"], protocol.CODE_INDETERMINATE)
        self.assertIn("error", payload)
        self.assertTrue(payload["error"].isascii())

    def test_nao_vaza_detalhe_sensivel(self) -> None:
        raw = protocol.error_frame(
            protocol.CODE_INDETERMINATE,
            "falhou para 123.456.789-00 com blob " + "A" * 60,
        )
        text = raw.decode()
        self.assertNotIn("123.456.789-00", text)
        self.assertNotIn("A" * 60, text)

    def test_codigo_desconhecido_vira_interno(self) -> None:
        payload = json.loads(protocol.error_frame("codex_inventado").decode())
        self.assertEqual(payload["code"], protocol.CODE_INTERNAL)

    def test_is_error(self) -> None:
        self.assertTrue(protocol.is_error(protocol.error_frame(protocol.CODE_PROTOCOL)))
        self.assertFalse(protocol.is_error(b'{"version":"1"}'))
        self.assertFalse(protocol.is_error(b"lixo"))


if __name__ == "__main__":
    unittest.main()
