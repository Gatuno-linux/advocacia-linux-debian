"""Xwayland dedicado de verdade: Xauthority, WM mínimo e limpeza.

Roda contra o Xwayland do sistema, num display da faixa reservada, com um
cliente X11 sintético criado por ``ctypes`` — nada de assinador, token ou PIN.
Se o ambiente não tiver Wayland/Xwayland, o teste é **pulado** e o relatório diz
"não verificado", nunca "aprovado".

O que fica provado aqui:

* conexão **autorizada** funciona e conexão **sem cookie** é recusada (o que o
  ``-ac`` do wrapper antigo permitia a qualquer usuário);
* o WM mínimo intercepta o ``MapRequest`` e ajusta o cliente ao tamanho da raiz
  de 340x170 — o motivo de ele existir;
* o encerramento remove socket, arquivo de trava e Xauthority;
* um cliente que morre no meio não derruba o WM (o ``BadWindow`` que, sem
  tratador de erro no Xlib, encerrava o processo).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from support import wait_until  # noqa: E402

from advbr_websigner import display as display_module  # noqa: E402
from advbr_websigner.xwm import MiniWindowManager  # noqa: E402


def xwayland_available() -> bool:
    if not shutil.which("Xwayland"):
        return False
    if not os.environ.get("WAYLAND_DISPLAY"):
        return False
    base = os.environ.get("XDG_RUNTIME_DIR", "")
    return bool(base) and os.path.exists(os.path.join(base, os.environ["WAYLAND_DISPLAY"]))


class XClient:
    """Cliente X11 mínimo: abre display, cria janela grande, mapeia."""

    def __init__(self, display: str, auth_path: str) -> None:
        name = ctypes.util.find_library("X11") or "libX11.so.6"
        self.x11 = ctypes.CDLL(name)
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XCreateSimpleWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_ulong,
        ]
        self.x11.XCreateSimpleWindow.restype = ctypes.c_ulong
        self.x11.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XFlush.argtypes = [ctypes.c_void_p]
        self.x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XGetGeometry.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ]
        self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        self.auth_path = auth_path
        self.display = display
        self.dpy = None

    def open(self) -> bool:
        saved = {key: os.environ.get(key) for key in ("DISPLAY", "XAUTHORITY")}
        os.environ["DISPLAY"] = self.display
        os.environ["XAUTHORITY"] = self.auth_path
        try:
            self.dpy = self.x11.XOpenDisplay(self.display.encode())
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        return bool(self.dpy)

    def create(self, width: int = 800, height: int = 600) -> int:
        root = int(self.x11.XDefaultRootWindow(self.dpy))
        return int(
            self.x11.XCreateSimpleWindow(self.dpy, root, 10, 10, width, height, 0, 0, 0x202020)
        )

    def map(self, window: int) -> None:
        self.x11.XMapWindow(self.dpy, window)
        self.x11.XSync(self.dpy, 0)

    def destroy(self, window: int) -> None:
        self.x11.XDestroyWindow(self.dpy, window)
        self.x11.XSync(self.dpy, 0)

    def geometry(self, window: int):
        root = ctypes.c_ulong()
        x = ctypes.c_int()
        y = ctypes.c_int()
        w = ctypes.c_uint()
        h = ctypes.c_uint()
        bw = ctypes.c_uint()
        depth = ctypes.c_uint()
        status = self.x11.XGetGeometry(
            self.dpy, window, ctypes.byref(root), ctypes.byref(x), ctypes.byref(y),
            ctypes.byref(w), ctypes.byref(h), ctypes.byref(bw), ctypes.byref(depth),
        )
        if not status:
            return None
        return (x.value, y.value, w.value, h.value)

    def close(self) -> None:
        if self.dpy:
            self.x11.XCloseDisplay(self.dpy)
            self.dpy = None


class OpenDisplayWithoutCookieTests(unittest.TestCase):
    def test_sem_cookie_recusado(self) -> None:
        """O que ``-ac`` deixava passar: conexão sem autorização."""
        if not xwayland_available():
            self.skipTest("Xwayland/Wayland indisponível neste ambiente")
        runtime = tempfile.mkdtemp(prefix="advbr-xauth-", dir="/tmp")
        os.chmod(runtime, 0o700)
        number = display_module.allocate_display()
        if number is None:
            self.skipTest("nenhum display livre")
        session = display_module.XwaylandSession(number, runtime)
        try:
            session.start()
        except Exception as error:  # pragma: no cover - ambiente sem Xwayland
            shutil.rmtree(runtime, ignore_errors=True)
            self.skipTest(f"Xwayland não subiu: {error}")
        try:
            unauthorized = XClient(session.display, "/nao/existe/Xauthority")
            unauthorized.auth_path = os.path.join(runtime, "Xauthority-inexistente")
            self.assertFalse(
                unauthorized.open(),
                "conexão sem cookie foi aceita: controle de acesso X11 inativo",
            )
            if unauthorized.dpy:  # pragma: no cover - só se o acima falhar
                unauthorized.close()
        finally:
            session.stop()
            shutil.rmtree(runtime, ignore_errors=True)


class LiveSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        if not xwayland_available():
            self.skipTest("Xwayland/Wayland indisponível neste ambiente")
        self.runtime = tempfile.mkdtemp(prefix="advbr-xw-live-", dir="/tmp")
        os.chmod(self.runtime, 0o700)
        number = display_module.allocate_display()
        if number is None:
            self.skipTest("nenhum display livre na faixa reservada")
        self.session = display_module.XwaylandSession(number, self.runtime)
        try:
            self.session.start()
        except Exception as error:  # pragma: no cover
            shutil.rmtree(self.runtime, ignore_errors=True)
            self.skipTest(f"Xwayland não subiu: {error}")
        self.wm = MiniWindowManager(
            display=self.session.display, auth_path=self.session.auth_path
        ).start()
        self.client = XClient(self.session.display, self.session.auth_path)

    def tearDown(self) -> None:
        self.client.close()
        self.wm.stop()
        self.session.stop()
        shutil.rmtree(self.runtime, ignore_errors=True)

    def test_conexao_autorizada(self) -> None:
        self.assertTrue(self.client.open())

    def test_wm_ajusta_janela_ao_tamanho_da_raiz(self) -> None:
        self.assertTrue(self.client.open())
        window = self.client.create(800, 600)
        self.client.map(window)
        self.assertTrue(
            wait_until(lambda: self.client.geometry(window)[2:] == (340, 170), timeout=6),
            f"geometria inesperada: {self.client.geometry(window)}",
        )
        self.assertEqual(self.wm.mapped_count(), 1)
        self.client.destroy(window)
        self.assertTrue(wait_until(lambda: self.wm.mapped_count() == 0, timeout=6))

    def test_cliente_que_morre_nao_derruba_o_wm(self) -> None:
        self.assertTrue(self.client.open())
        window = self.client.create(400, 300)
        self.client.map(window)
        self.client.destroy(window)
        window2 = self.client.create(500, 400)
        self.client.map(window2)
        self.assertTrue(
            wait_until(lambda: self.client.geometry(window2)[2:] == (340, 170), timeout=6),
            "o WM parou de responder depois de um cliente destruir a janela",
        )
        self.assertFalse(self.wm.failed.is_set(), "o laço do WM terminou com erro")
        self.client.destroy(window2)

    def test_xauthority_privado(self) -> None:
        stat = os.stat(self.session.auth_path)
        self.assertEqual(stat.st_mode & 0o777, 0o600)
        self.assertEqual(stat.st_size, 46)  # família + endereço vazio + "70".."79" + nome + cookie

    def test_encerramento_limpa_socket(self) -> None:
        number = self.session.number
        # Fechar o cliente antes: o Xlib encerra o processo se a conexão cair
        # com o descritor aberto (comportamento do próprio Xlib).
        self.client.close()
        self.wm.stop()
        self.session.stop()
        self.assertFalse(os.path.exists(display_module.socket_for(number)))
        self.assertFalse(os.path.exists(display_module.lock_for(number)))
        self.assertFalse(os.path.exists(self.session.auth_path))


if __name__ == "__main__":
    unittest.main()
