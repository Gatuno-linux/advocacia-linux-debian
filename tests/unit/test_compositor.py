"""Compositor: leitura de janelas e controle por capacidade, sem Niri."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import AdvBrTestCase  # noqa: E402

from advbr_websigner import compositor  # noqa: E402

FAKE = r"""#!/usr/bin/env python3
import json, os, sys
STATE = os.environ["FAKE_UMBRIEL_STATE"]
args = sys.argv[1:]
if args[:2] == ["subscribe", "windows"]:
    windows = json.loads(open(os.path.join(STATE, "windows.json")).read())
    print(json.dumps({"data": windows}))
    sys.exit(0)
if args and args[0] == "msg":
    with open(os.path.join(STATE, "calls.log"), "a") as handle:
        handle.write(" ".join(args[1:]) + "\n")
    sys.exit(0)
sys.exit(1)
"""


def window(**overrides):
    base = {
        "id": "abc",
        "app_id": "org.freedesktop.Xwayland",
        "title": "Xwayland on :74",
        "pid": 999,
        "visible": True,
        "scratchpad": "",
        "focused": True,
        "floating": True,
        "xwayland": True,
    }
    base.update(overrides)
    return base


class FakeCompositorCase(AdvBrTestCase):
    def setUp(self) -> None:
        self.state = tempfile.mkdtemp(prefix="advbr-comp-", dir="/tmp")
        os.chmod(self.state, 0o700)
        self.binary = os.path.join(self.state, "umbriel")
        with open(self.binary, "w", encoding="utf-8") as handle:
            handle.write(FAKE)
        os.chmod(self.binary, 0o700)
        os.environ["FAKE_UMBRIEL_STATE"] = self.state
        self.addCleanup(os.environ.pop, "FAKE_UMBRIEL_STATE", None)
        self.windows_path = os.path.join(self.state, "windows.json")
        self.calls_path = os.path.join(self.state, "calls.log")
        self.set_windows([window()])
        self.umbriel = compositor.UmbrielCompositor(binary=self.binary, cache_ttl=0.0)

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.state, ignore_errors=True)

    def set_windows(self, windows) -> None:
        with open(self.windows_path, "w", encoding="utf-8") as handle:
            json.dump(windows, handle)

    def calls(self):
        try:
            with open(self.calls_path, "r", encoding="utf-8") as handle:
                return [line.strip() for line in handle if line.strip()]
        except FileNotFoundError:
            return []


class WindowInfoTests(AdvBrTestCase):
    def test_from_json(self) -> None:
        info = compositor.WindowInfo.from_json(window())
        self.assertEqual(info.id, "abc")
        self.assertTrue(info.xwayland)
        self.assertEqual(info.scratchpad, "")

    def test_campos_ausentes(self) -> None:
        info = compositor.WindowInfo.from_json({})
        self.assertEqual(info.id, "")
        self.assertTrue(info.visible)


class UmbrielTests(FakeCompositorCase):
    def test_lista_janelas(self) -> None:
        windows = self.umbriel.windows()
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].app_id, compositor.XWAYLAND_APP_ID)

    def test_encontra_por_titulo(self) -> None:
        found = self.umbriel.find_xwayland(":74")
        self.assertIsNotNone(found)
        self.assertEqual(found.id, "abc")

    def test_nao_encontra_display_errado(self) -> None:
        self.assertIsNone(self.umbriel.find_xwayland(":75"))

    def test_adotar_move_para_scratchpad(self) -> None:
        self.umbriel.adopt(self.umbriel.find_xwayland(":74"))
        self.assertIn("window-toggle-scratchpad", self.calls())

    def test_adotar_nao_repete_se_ja_esta_escondida(self) -> None:
        self.set_windows([window(visible=False, scratchpad="default")])
        self.assertTrue(self.umbriel.adopt(self.umbriel.find_xwayland(":74")))
        self.assertEqual(self.calls(), [])

    def test_revelar_usa_scratchpad_toggle_quando_exclusivo(self) -> None:
        self.set_windows([window(visible=False, scratchpad="default")])
        self.umbriel.reveal(self.umbriel.find_xwayland(":74"))
        self.assertIn("scratchpad-toggle", self.calls())

    def test_revelar_usa_focus_quando_scratchpad_compartilhado(self) -> None:
        self.set_windows(
            [
                window(visible=False, scratchpad="default"),
                window(id="outra", title="Alacritty", app_id="Alacritty",
                       visible=False, scratchpad="default", xwayland=False),
            ]
        )
        self.umbriel.reveal(self.umbriel.find_xwayland(":74"))
        calls = self.calls()
        self.assertTrue(any("window-focus abc" in call for call in calls), calls)
        self.assertNotIn("scratchpad-toggle", calls)

    def test_conceal_quando_visivel(self) -> None:
        self.umbriel.conceal(self.umbriel.find_xwayland(":74"))
        self.assertTrue(self.calls())

    def test_adotar_minimiza_quando_minimizavel(self) -> None:
        self.set_windows([window(minimizable=True, visible=True, focused=False)])
        self.umbriel.adopt(self.umbriel.find_xwayland(":74"))
        self.assertEqual(self.calls(), ["window-minimize abc"])

    def test_subscribe_continuo_le_primeira_linha_sem_timeout(self) -> None:
        stream_bin = os.path.join(self.state, "umbriel-stream")
        with open(stream_bin, "w", encoding="utf-8") as handle:
            handle.write(
                "#!/usr/bin/env python3\n"
                "import json, os, sys, time\n"
                "if sys.argv[1:3] == ['subscribe', 'windows']:\n"
                "    data = json.loads(open(os.path.join(os.environ['FAKE_UMBRIEL_STATE'], 'windows.json')).read())\n"
                "    print(json.dumps({'data': data}), flush=True)\n"
                "    time.sleep(30)\n"
            )
        os.chmod(stream_bin, 0o700)
        comp = compositor.UmbrielCompositor(binary=stream_bin, timeout=1.0, cache_ttl=0.0)
        windows = comp.windows()
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].id, "abc")

    def test_binario_ausente_nao_estoura(self) -> None:
        broken = compositor.UmbrielCompositor(binary="/nao/existe/umbriel")
        self.assertEqual(broken.windows(), [])
        self.assertFalse(broken.msg("window-focus", "x"))

    def test_saida_invalida_nao_estoura(self) -> None:
        with open(self.windows_path, "w", encoding="utf-8") as handle:
            handle.write("isso nao e json")
        self.assertEqual(self.umbriel.windows(), [])


class DetectTests(AdvBrTestCase):
    def test_forcar_nulo(self) -> None:
        self.assertIsInstance(compositor.detect("none"), compositor.NullCompositor)

    def test_forcar_umbriel(self) -> None:
        self.assertIsInstance(compositor.detect("umbriel"), compositor.UmbrielCompositor)

    def test_sem_umbriel_no_path(self) -> None:
        with mock.patch.object(compositor.shutil, "which", return_value=None):
            self.assertIsInstance(compositor.detect(), compositor.NullCompositor)

    def test_com_umbriel_no_path(self) -> None:
        with mock.patch.object(compositor.shutil, "which", return_value="/usr/bin/umbriel"):
            self.assertIsInstance(compositor.detect(), compositor.UmbrielCompositor)

    def test_nulo_nao_faz_nada(self) -> None:
        nulo = compositor.NullCompositor()
        self.assertFalse(nulo.available)
        self.assertEqual(nulo.windows(), [])
        self.assertFalse(nulo.reveal(compositor.WindowInfo.from_json(window())))
        self.assertFalse(nulo.conceal(compositor.WindowInfo.from_json(window())))


class NoNiriTests(AdvBrTestCase):
    def test_codigo_nao_invoca_niri(self) -> None:
        """Auditoria item 8: nenhum ``argv`` com ``niri`` no código.

        A análise é sintática (AST): menção em comentário ou docstring
        explicando por que o Niri saiu é legítima; o que não pode existir é
        ``"niri"`` como elemento de lista de argumentos — ou seja, execução.
        """
        import ast

        root = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "src",
            "advbr_websigner",
        )
        offenders = []
        for entry in sorted(os.listdir(root)):
            if not entry.endswith(".py"):
                continue
            path = os.path.join(root, entry)
            with open(path, "r", encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=path)
            for node in ast.walk(tree):
                if not isinstance(node, (ast.List, ast.Tuple)):
                    continue
                for element in node.elts:
                    if isinstance(element, ast.Constant) and element.value == "niri":
                        offenders.append(entry)
                        break
        self.assertEqual(offenders, [], f"execução de Niri encontrada em {offenders}")


if __name__ == "__main__":
    unittest.main()
