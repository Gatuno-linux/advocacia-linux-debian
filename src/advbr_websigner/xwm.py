"""Gerenciador de janelas mínimo no Xwayland dedicado.

Por que ele existe: o Xwayland sobe *rootful* e sem gerenciador de janelas. A
janela do ``Lacuna.WebPkiCore`` (Avalonia 0.10.22) é desenhada maior que a raiz
de 340x170 e, sem ninguém para reposicioná-la, aparece cortada. Este WM mínimo
faz só o necessário: intercepta ``MapRequest``, ajusta o cliente ao tamanho da
raiz, mapeia e dá foco.

Correções em relação ao original (auditoria, itens 8, 9, 13 e 15):

* **sem Niri**: nada de ``niri msg``. O aviso de janela vai para o
  :mod:`advbr_websigner.compositor`, que fala com o Umbriel por capacidade;
* **orientado a eventos**: ``select`` no descritor da conexão X em vez de laço
  com ``sleep(0.01)`` acordando 100 vezes por segundo (item 13);
* **estruturas de verdade**: eventos são lidos por ``ctypes.Structure`` com o
  layout do Xlib, não por deslocamento numérico fixo;
* **tratador de erro X**: sem ele, um ``BadWindow`` (cliente que morre entre o
  evento e o ``XMoveResizeWindow``) faz o Xlib encerrar o processo — ou seja,
  derrubar o daemon inteiro (itens 9 e 15);
* **exceção não silenciosa**: falha de carregamento do Xlib é registrada no
  diagnóstico e o WM simplesmente não sobe, sem laço infinito;
* **estado sob trava**: o conjunto de janelas mapeadas é protegido, porque é
  lido pelo laço principal para decidir se a janela deve aparecer.

Este módulo não conhece PIN, token nem assinador: só geometria e foco.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import select
import threading
import time
from typing import Callable, Optional, Set

from .diag import get_logger

# Máscaras de evento do X11.
SUBSTRUCTURE_NOTIFY_MASK = 1 << 19
SUBSTRUCTURE_REDIRECT_MASK = 1 << 20
EXPOSURE_MASK = 1 << 15

# Tipos de evento que interessam.
EXPOSE = 12
DESTROY_NOTIFY = 17
UNMAP_NOTIFY = 18
MAP_REQUEST = 20
CONFIGURE_REQUEST = 23

REVERT_TO_PARENT = 2

#: ``XEvent`` é uma união de 24 ``long`` em 64 bits.
XEVENT_SIZE = 192

#: Cores do vazio (ARGB "pixel" indexado no visual do servidor).
BACKGROUND = 0x101014
FOREGROUND = 0xB9BEC8
LABEL = b"Conectando ao token digital..."


class _XAnyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
    ]


class _XExposeEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("count", ctypes.c_int),
    ]


class _XMapRequestEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("parent", ctypes.c_ulong),
        ("window", ctypes.c_ulong),
    ]


class _XConfigureRequestEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("parent", ctypes.c_ulong),
        ("window", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("border_width", ctypes.c_int),
        ("above", ctypes.c_ulong),
        ("detail", ctypes.c_int),
        ("value_mask", ctypes.c_ulong),
    ]


class _XUnmapEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("event", ctypes.c_ulong),
        ("window", ctypes.c_ulong),
        ("from_configure", ctypes.c_int),
    ]


class _XDestroyWindowEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("event", ctypes.c_ulong),
        ("window", ctypes.c_ulong),
    ]


_ERROR_HANDLER = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p
)

#: Tratador de erro de E/S do Xlib. Devolver **não** é opção: o Xlib encerra o
#: processo quando o tratador retorna. Aqui a saída é explícita e com código
#: próprio, para o log dizer o que aconteceu em vez de "saiu com 1".
_IO_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)

IO_ERROR_EXIT_CODE = 3


class MiniWindowManager:
    """WM mínimo: um cliente por vez, ajustado à raiz."""

    def __init__(
        self,
        display: str,
        width: int = 340,
        height: int = 170,
        auth_path: Optional[str] = None,
        on_change: Optional[Callable[[int], None]] = None,
    ) -> None:
        self.display = display
        self.width = width
        self.height = height
        self.auth_path = auth_path
        self.on_change = on_change
        self.stop_event = threading.Event()
        self.mapped: Set[int] = set()
        self.lock = threading.Lock()
        self.thread: Optional[threading.Thread] = None
        self.started = threading.Event()
        self.failed = threading.Event()
        self._error_handler = None
        self._io_error_handler = None
        self._x11 = None
        self._log = get_logger()

    # -- estado ---------------------------------------------------------
    def mapped_count(self) -> int:
        with self.lock:
            return len(self.mapped)

    def anything_mapped(self) -> bool:
        return self.mapped_count() > 0

    def _notify(self) -> None:
        if self.on_change is not None:
            try:
                self.on_change(self.mapped_count())
            except Exception:  # pragma: no cover - callback de terceiro
                self._log.warn("callback de mudança de janela falhou")

    # -- ciclo ----------------------------------------------------------
    def start(self) -> "MiniWindowManager":
        self.thread = threading.Thread(
            target=self._run, name="advbr-xwm", daemon=True
        )
        self.thread.start()
        self.started.wait(timeout=3.0)
        return self

    def stop(self, grace: float = 1.0) -> None:
        self.stop_event.set()
        if self.thread is not None and self.thread.is_alive():
            self.thread.join(timeout=grace)
        self.thread = None

    # -- implementação --------------------------------------------------
    def _load_x11(self):
        name = ctypes.util.find_library("X11") or "libX11.so.6"
        x11 = ctypes.CDLL(name)
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XConnectionNumber.argtypes = [ctypes.c_void_p]
        x11.XConnectionNumber.restype = ctypes.c_int
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
        x11.XPending.argtypes = [ctypes.c_void_p]
        x11.XPending.restype = ctypes.c_int
        x11.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        x11.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XMoveResizeWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint,
        ]
        x11.XSetInputFocus.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong,
        ]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x11.XSetWindowBackground.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
        ]
        x11.XClearWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XCreateGC.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
        ]
        x11.XCreateGC.restype = ctypes.c_void_p
        x11.XSetForeground.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        x11.XDrawString.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_int,
            ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
        ]
        x11.XFreeGC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        x11.XSetErrorHandler.argtypes = [_ERROR_HANDLER]
        x11.XSetErrorHandler.restype = ctypes.c_void_p
        x11.XSetIOErrorHandler.argtypes = [_IO_ERROR_HANDLER]
        x11.XSetIOErrorHandler.restype = ctypes.c_void_p
        return x11

    def _run(self) -> None:
        dpy = None
        try:
            self._x11 = self._load_x11()
        except OSError as error:
            self._log.warn("Xlib indisponível, sem WM no display %s: %s", self.display, error)
            self.failed.set()
            self.started.set()
            return

        x11 = self._x11
        # Um erro X não pode encerrar o processo: o Xlib, por padrão, chama exit(1).
        def _on_error(_display, _event):
            return 0

        self._error_handler = _ERROR_HANDLER(_on_error)

        def _on_io_error(_display):
            # O servidor X desapareceu. O Xlib encerraria o processo sozinho,
            # sem diagnóstico; aqui sai com código próprio e mensagem curta.
            try:
                self._log.error(
                    "conexão X perdida em %s; daemon encerrando", self.display
                )
            finally:
                os._exit(IO_ERROR_EXIT_CODE)
            return 0  # pragma: no cover - os._exit não retorna

        self._io_error_handler = _IO_ERROR_HANDLER(_on_io_error)
        try:
            x11.XSetErrorHandler(self._error_handler)
            x11.XSetIOErrorHandler(self._io_error_handler)
        except Exception:  # pragma: no cover - Xlib antigo
            pass

        # O Xlib lê DISPLAY/XAUTHORITY do ambiente: variáveis trocadas apenas
        # durante a abertura da conexão, e restauradas em seguida para não
        # contaminar o ambiente do daemon (que lança outros processos).
        saved = {key: os.environ.get(key) for key in ("DISPLAY", "XAUTHORITY")}
        os.environ["DISPLAY"] = self.display
        if self.auth_path:
            os.environ["XAUTHORITY"] = self.auth_path

        try:
            for _ in range(60):
                if self.stop_event.is_set():
                    self.started.set()
                    return
                dpy = x11.XOpenDisplay(self.display.encode())
                if dpy:
                    break
                time.sleep(0.05)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

        if not dpy:
            self._log.warn("não foi possível abrir o display %s", self.display)
            self.failed.set()
            self.started.set()
            return

        try:
            root = x11.XDefaultRootWindow(dpy)
            x11.XSelectInput(
                dpy, root, SUBSTRUCTURE_REDIRECT_MASK | SUBSTRUCTURE_NOTIFY_MASK | EXPOSURE_MASK
            )
            x11.XSetWindowBackground(dpy, root, BACKGROUND)
            x11.XClearWindow(dpy, root)
            self._paint(dpy, root)
            x11.XSync(dpy, 0)
            self.started.set()
            self._loop(dpy, root)
        except Exception as error:  # pragma: no cover - falha inesperada do Xlib
            self._log.warn("WM encerrou com erro em %s: %s", self.display, error)
            self.failed.set()
        finally:
            self.started.set()
            try:
                x11.XCloseDisplay(dpy)
            except Exception:  # pragma: no cover
                pass

    def _paint(self, dpy: int, root: int) -> None:
        x11 = self._x11
        gc = x11.XCreateGC(dpy, root, 0, None)
        if not gc:  # pragma: no cover - sem GC não há texto, mas o fundo vale
            return
        try:
            x11.XSetForeground(dpy, gc, FOREGROUND)
            x11.XDrawString(dpy, root, gc, 24, self.height // 2, LABEL, len(LABEL))
        finally:
            x11.XFreeGC(dpy, gc)

    def _loop(self, dpy: int, root: int) -> None:
        x11 = self._x11
        fd = x11.XConnectionNumber(dpy)
        buf = (ctypes.c_byte * XEVENT_SIZE)()
        while not self.stop_event.is_set():
            try:
                ready, _, _ = select.select([fd], [], [], 0.5)
            except (OSError, ValueError):  # pragma: no cover - fd fechado
                return
            if not ready:
                continue
            while x11.XPending(dpy) > 0:
                if self.stop_event.is_set():
                    return
                x11.XNextEvent(dpy, buf)
                self._handle(dpy, root, buf)

    def _handle(self, dpy: int, root: int, buf) -> None:
        x11 = self._x11
        event_type = ctypes.cast(buf, ctypes.POINTER(ctypes.c_int)).contents.value
        if event_type == MAP_REQUEST:
            event = ctypes.cast(buf, ctypes.POINTER(_XMapRequestEvent)).contents
            with self.lock:
                self.mapped.add(int(event.window))
            x11.XMoveResizeWindow(
                dpy, event.window, 0, 0, self.width, self.height
            )
            x11.XMapWindow(dpy, event.window)
            x11.XSetInputFocus(dpy, event.window, REVERT_TO_PARENT, 0)
            x11.XFlush(dpy)
            self._notify()
        elif event_type == CONFIGURE_REQUEST:
            event = ctypes.cast(buf, ctypes.POINTER(_XConfigureRequestEvent)).contents
            width = int(event.width) or self.width
            height = int(event.height) or self.height
            x11.XMoveResizeWindow(dpy, event.window, 0, 0, width, height)
            x11.XFlush(dpy)
        elif event_type in (UNMAP_NOTIFY, DESTROY_NOTIFY):
            window = self._window_of(buf, event_type)
            removed = False
            with self.lock:
                if window in self.mapped:
                    self.mapped.discard(window)
                    removed = True
            if removed:
                if not self.anything_mapped():
                    x11.XClearWindow(dpy, root)
                    self._paint(dpy, root)
                x11.XFlush(dpy)
                self._notify()
        elif event_type == EXPOSE:
            event = ctypes.cast(buf, ctypes.POINTER(_XExposeEvent)).contents
            if int(event.window) == int(root) and int(event.count) == 0:
                self._paint(dpy, root)
                x11.XFlush(dpy)

    @staticmethod
    def _window_of(buf, event_type: int) -> int:
        if event_type == UNMAP_NOTIFY:
            return int(ctypes.cast(buf, ctypes.POINTER(_XUnmapEvent)).contents.window)
        return int(
            ctypes.cast(buf, ctypes.POINTER(_XDestroyWindowEvent)).contents.window
        )


__all__ = ["MiniWindowManager", "XEVENT_SIZE", "LABEL", "IO_ERROR_EXIT_CODE"]
