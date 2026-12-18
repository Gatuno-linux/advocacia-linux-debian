"""Segurança: sanitização, permissões, SO_PEERCRED, trava e symlink."""

from __future__ import annotations

import os
import socket
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import AdvBrTestCase, temporary_env  # noqa: E402

from advbr_websigner import security  # noqa: E402
from advbr_websigner.errors import SecurityError  # noqa: E402


class SanitizeTests(AdvBrTestCase):
    def test_cpf_removido(self) -> None:
        self.assertNotIn("123.456.789-00", security.sanitize("titular 123.456.789-00 falhou"))

    def test_cnpj_removido(self) -> None:
        self.assertNotIn("12.345.678/0001-90", security.sanitize("cnpj 12.345.678/0001-90"))

    def test_pin_removido(self) -> None:
        text = security.sanitize("pin=1234 recebido")
        self.assertNotIn("1234", text)
        self.assertIn("<removido>", text)

    def test_blob_longo_removido(self) -> None:
        text = security.sanitize("assinatura " + "QUJD" * 30)
        self.assertNotIn("QUJDQUJD", text)

    def test_truncamento(self) -> None:
        text = security.sanitize("a" * 1000, limit=50)
        self.assertLessEqual(len(text), 50)

    def test_quebras_de_linha_achatadas(self) -> None:
        self.assertNotIn("\n", security.sanitize("a\nb\r\nc"))

    def test_none_e_bytes(self) -> None:
        self.assertEqual(security.sanitize(None), "")
        self.assertEqual(security.sanitize(b"ok"), "ok")


class UmaskTests(AdvBrTestCase):
    def test_umask_restritiva(self) -> None:
        previous = os.umask(0o022)
        try:
            security.harden_umask()
            self.assertEqual(os.umask(0o022), 0o077)
        finally:
            os.umask(previous)


class PeerCredentialTests(AdvBrTestCase):
    def test_mesmo_usuario_aceito(self) -> None:
        left, right = socket.socketpair()
        try:
            pid, uid, gid = security.require_same_user(left)
            self.assertEqual(uid, os.geteuid())
            self.assertEqual(gid, os.getegid())
            self.assertGreater(pid, 0)
        finally:
            left.close()
            right.close()

    def test_uid_diferente_recusado(self) -> None:
        left, right = socket.socketpair()
        try:
            original = security.peer_credentials
            security.peer_credentials = lambda _sock: (4242, os.geteuid() + 1, 0)  # type: ignore[assignment]
            try:
                with self.assertRaises(SecurityError):
                    security.require_same_user(left)
            finally:
                security.peer_credentials = original  # type: ignore[assignment]
        finally:
            left.close()
            right.close()


class FileTests(AdvBrTestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="advbr-sec-", dir="/tmp")
        os.chmod(self.dir, 0o700)

    def tearDown(self) -> None:
        for entry in os.listdir(self.dir):
            path = os.path.join(self.dir, entry)
            if not os.path.islink(path):
                os.chmod(path, 0o600)
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def test_arquivo_privado(self) -> None:
        path = os.path.join(self.dir, "x")
        security.write_private_file(path, b"segredo", mode=0o600)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_trava_sem_seguir_symlink(self) -> None:
        target = os.path.join(self.dir, "alvo")
        link = os.path.join(self.dir, "trava")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("nao me apague")
        os.symlink(target, link)
        with self.assertRaises(SecurityError):
            security.open_lock_file(link)
        self.assertTrue(os.path.exists(target))

    def test_unlink_if_owned_recusa_symlink(self) -> None:
        target = os.path.join(self.dir, "alvo2")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("x")
        link = os.path.join(self.dir, "link")
        os.symlink(target, link)
        self.assertFalse(security.unlink_if_owned(link))
        self.assertTrue(os.path.exists(link))

    def test_unlink_if_owned_remove_socket_nosso(self) -> None:
        path = os.path.join(self.dir, "s.sock")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(path)
        sock.close()
        self.assertTrue(security.unlink_if_owned(path))
        self.assertFalse(os.path.exists(path))

    def test_unlink_if_owned_ignora_inexistente(self) -> None:
        self.assertFalse(security.unlink_if_owned(os.path.join(self.dir, "nao_existe")))

    def test_refuse_symlink(self) -> None:
        link = os.path.join(self.dir, "l2")
        os.symlink("/etc/passwd", link)
        with self.assertRaises(SecurityError):
            security.refuse_symlink(link)
        security.refuse_symlink(os.path.join(self.dir, "inexistente"))

    def test_stderr_nao_usa_stdout(self) -> None:
        import contextlib
        import io

        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            security.stderr("mensagem de teste")
        self.assertEqual(out.getvalue(), "")
        self.assertIn("mensagem de teste", err.getvalue())


class EnvParsingTests(AdvBrTestCase):
    def test_int_from_env(self) -> None:
        with temporary_env(ADVBR_TESTE_INT="42", ADVBR_TESTE_RUIM="abc"):
            from advbr_websigner.paths import int_from_env

            self.assertEqual(int_from_env("ADVBR_TESTE_INT", 7), 42)
            self.assertEqual(int_from_env("ADVBR_TESTE_RUIM", 7), 7)
            self.assertEqual(int_from_env("ADVBR_NAO_EXISTE", 7), 7)


if __name__ == "__main__":
    unittest.main()
