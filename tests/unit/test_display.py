"""Display: alocação sem reutilizar display ocupado e Xauthority privado.

O teste central aqui é a reprodução do defeito #4 da auditoria: com **todos** os
displays da faixa ocupados, o wrapper antigo devolvia ``":79"`` e reaproveitava o
servidor de outro processo. O correto é não devolver nenhum.
"""

from __future__ import annotations

import os
import stat
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import AdvBrTestCase, temporary_env  # noqa: E402

from advbr_websigner import display  # noqa: E402
from advbr_websigner.errors import DisplayUnavailable, SecurityError  # noqa: E402


class DisplayRangeTests(AdvBrTestCase):
    def test_padrao(self) -> None:
        self.assertEqual(list(display.display_range()), list(range(70, 80)))

    def test_configuravel(self) -> None:
        with temporary_env(ADVBR_DISPLAY_RANGE="90-92"):
            self.assertEqual(list(display.display_range()), [90, 91, 92])

    def test_configuracao_invalida_cai_no_padrao(self) -> None:
        for bad in ("x-y", "80-70", "0-3", ""):
            with temporary_env(ADVBR_DISPLAY_RANGE=bad):
                self.assertEqual(list(display.display_range()), list(range(70, 80)))


class AllocationTests(AdvBrTestCase):
    """Ocupação real em disco, sem tocar em /tmp de verdade."""

    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="advbr-x11-", dir="/tmp")
        patcher_socket = mock.patch.object(
            display, "socket_for", lambda number: os.path.join(self.dir, f"X{number}")
        )
        patcher_lock = mock.patch.object(
            display, "lock_for", lambda number: os.path.join(self.dir, f".X{number}-lock")
        )
        patcher_socket.start()
        patcher_lock.start()
        self.addCleanup(patcher_socket.stop)
        self.addCleanup(patcher_lock.stop)

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def _ocupa(self, number: int) -> None:
        with open(os.path.join(self.dir, f".X{number}-lock"), "w", encoding="utf-8") as handle:
            handle.write("12345\n")

    def test_primeiro_livre(self) -> None:
        self.assertEqual(display.allocate_display(), 70)
        self._ocupa(70)
        self.assertEqual(display.allocate_display(), 71)

    def test_todos_ocupados_devolve_none(self) -> None:
        """Defeito #4: nunca devolver um display ocupado."""
        for number in range(70, 80):
            self._ocupa(number)
        self.assertIsNone(display.allocate_display())

    def test_nunca_devolve_display_ocupado(self) -> None:
        for number in range(70, 80):
            if number != 77:
                self._ocupa(number)
        chosen = display.allocate_display()
        self.assertEqual(chosen, 77)
        self.assertFalse(display.is_display_in_use(chosen))

    def test_faixa_esgotada_nao_cai_no_ultimo(self) -> None:
        for number in range(70, 80):
            self._ocupa(number)
        self.assertNotEqual(display.allocate_display(), 79)


class XauthorityTests(AdvBrTestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="advbr-xauth-", dir="/tmp")
        os.chmod(self.dir, 0o700)

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def test_formato_do_registro(self) -> None:
        cookie = bytes(range(16))
        record = display.xauthority_record(":74", cookie)
        family, addr_len, num_len = struct.unpack(">HHH", record[:6])
        self.assertEqual(family, 0xFFFF)
        self.assertEqual(addr_len, 0)
        self.assertEqual(num_len, 2)
        offset = 6
        self.assertEqual(record[offset : offset + 2], b"74")
        offset += 2
        (name_len,) = struct.unpack(">H", record[offset : offset + 2])
        offset += 2
        self.assertEqual(record[offset : offset + name_len], b"MIT-MAGIC-COOKIE-1")
        offset += name_len
        (data_len,) = struct.unpack(">H", record[offset : offset + 2])
        offset += 2
        self.assertEqual(data_len, 16)
        self.assertEqual(record[offset : offset + 16], cookie)
        self.assertEqual(offset + 16, len(record))

    def test_arquivo_privado_e_legivel_pelo_xauth(self) -> None:
        path = os.path.join(self.dir, "Xauthority-74")
        display.write_xauthority(path, ":74")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        checked = display.xauthority_matches_with_xauth(path)
        if checked is None:
            self.skipTest("xauth não instalado: contraprova independente indisponível")
        self.assertTrue(checked, "o xauth não reconheceu o arquivo escrito em Python")

    def test_cookie_tamanho_errado(self) -> None:
        with self.assertRaises(SecurityError):
            display.write_xauthority(os.path.join(self.dir, "x"), ":70", cookie=b"1")

    def test_cookies_diferentes_por_sessao(self) -> None:
        self.assertNotEqual(display.make_cookie(), display.make_cookie())


class SessionTests(AdvBrTestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="advbr-xw-", dir="/tmp")
        os.chmod(self.dir, 0o700)

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def test_binario_ausente(self) -> None:
        session = display.XwaylandSession(78, self.dir, binary="/nao/existe/Xwayland")
        with self.assertRaises(DisplayUnavailable):
            session.start()

    def test_display_ocupado_nao_e_reaproveitado(self) -> None:
        session = display.XwaylandSession(78, self.dir)
        with mock.patch.object(display, "is_display_in_use", return_value=True):
            with self.assertRaises(DisplayUnavailable):
                session.start()

    def test_runtime_ausente(self) -> None:
        session = display.XwaylandSession(78, os.path.join(self.dir, "nao_existe"))
        with self.assertRaises(DisplayUnavailable):
            session.start()

    def test_argv_sem_ac(self) -> None:
        """Defeito #5: ``-ac`` não pode voltar."""
        session = display.XwaylandSession(78, self.dir)
        argv = session.argv()
        self.assertNotIn("-ac", argv)
        self.assertIn("-auth", argv)
        self.assertIn("-nolisten", argv)


if __name__ == "__main__":
    unittest.main()
