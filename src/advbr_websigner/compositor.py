"""Controle da janela do Xwayland dedicado, por capacidades do compositor.

O wrapper original falava **Niri** por ``niri msg``. Nesta estação o Niri não
está instalado: os comandos nunca respondiam, ``niri_json`` devolvia ``None`` e
o código seguia como se a janela tivesse sido tratada. Foi assim que a
"janela vazia persistente" e a seleção de displays passaram a ser sintoma, e não
causa.

Aqui a detecção é por capacidade observada, não por palpite:

1. ``umbriel subscribe windows`` devolve um retrato em JSON com ``id``,
   ``app_id``, ``title``, ``pid``, ``visible`` e ``scratchpad``. Foi verificado
   nesta estação: o Xwayland aparece como ``app_id = org.freedesktop.Xwayland``,
   ``title = "Xwayland on :79"``, ``pid`` = PID do Xwayland.
2. ``umbriel msg window-focus <id>`` e ``window-toggle-scratchpad`` movem a
   janela para o scratchpad ``default`` (``visible: false``) e trazem de volta
   com ``scratchpad-toggle``. Verificado no mesmo teste.
3. Sem ``umbriel`` no PATH, o adaptador nulo assume: a janela fica visível e o
   posicionamento depende só da regra de janela do compositor. O limite é
   registrado no diagnóstico, não escondido.

Nada aqui altera configuração do compositor: a regra de janela do Umbriel é
responsabilidade do arquivo de configuração do usuário, e o exemplo está em
``integrations/umbriel/``.
"""

from __future__ import annotations

import json
import select
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import List, Optional

DEFAULT_SCRATCHPAD = "default"
XWAYLAND_APP_ID = "org.freedesktop.Xwayland"


@dataclass(frozen=True)
class WindowInfo:
    """Uma janela como o compositor a descreve."""

    id: str
    app_id: str
    title: str
    pid: int = -1
    visible: bool = True
    scratchpad: str = ""
    focused: bool = False
    floating: bool = False
    xwayland: bool = False
    minimizable: bool = False
    minimized: bool = False

    @classmethod
    def from_json(cls, data: dict) -> "WindowInfo":
        return cls(
            id=str(data.get("id", "")),
            app_id=str(data.get("app_id", "")),
            title=str(data.get("title", "")),
            pid=int(data.get("pid", -1) or -1),
            visible=bool(data.get("visible", True)),
            scratchpad=str(data.get("scratchpad", "") or ""),
            focused=bool(data.get("focused", False)),
            floating=bool(data.get("floating", False)),
            xwayland=bool(data.get("xwayland", False)),
            minimizable=bool(data.get("minimizable", False)),
            minimized=bool(data.get("minimized", False)),
        )


class Compositor:
    """Interface de controle de janela. ``available`` falso = só leitura."""

    name = "nenhum"
    available = False

    def windows(self) -> List[WindowInfo]:
        return []

    def find_xwayland(self, display: str) -> Optional[WindowInfo]:
        return None

    def adopt(self, window: WindowInfo) -> bool:
        """Coloca a janela no scratchpad, escondida. ``True`` se conseguiu."""
        return False

    def reveal(self, window: WindowInfo) -> bool:
        return False

    def conceal(self, window: WindowInfo) -> bool:
        return False

    def describe(self) -> str:
        return self.name


class NullCompositor(Compositor):
    """Sem IPC de compositor: a janela segue a regra do arquivo de configuração."""

    name = "sem-ipc"
    available = False


class UmbrielCompositor(Compositor):
    """Adaptador do Umbriel (Noctalia), verificado nesta estação.

    Todas as chamadas têm prazo, todas as falhas são silenciosas do ponto de
    vista do protocolo e visíveis no diagnóstico. O retrato de janelas é
    cacheado por ``cache_ttl`` segundos para não abrir um processo por consulta.
    """

    name = "umbriel"
    available = True

    def __init__(
        self,
        binary: str = "umbriel",
        timeout: float = 2.0,
        cache_ttl: float = 0.25,
    ) -> None:
        self.binary = binary
        self.timeout = timeout
        self.cache_ttl = cache_ttl
        self._cache: Optional[List[WindowInfo]] = None
        self._cache_at = 0.0
        self._lock = threading.Lock()

    # -- infraestrutura -------------------------------------------------
    def _run(self, args: List[str]) -> Optional[subprocess.CompletedProcess]:
        try:
            return subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.timeout,
                text=True,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

    def msg(self, *args: str) -> bool:
        """Envia uma ação ao compositor. ``True`` se ele aceitou."""
        result = self._run([self.binary, "msg", *args])
        if result is None:
            return False
        return result.returncode == 0

    def _subscribe_first_line(self, args: List[str]) -> Optional[str]:
        """Lê apenas o primeiro snapshot JSON de ``umbriel subscribe``.

        ``umbriel subscribe windows`` é um stream contínuo que nunca termina
        sozinho: usar ``subprocess.run`` sempre estourava o timeout. Lendo só a
        primeira linha e encerrando o processo, obtemos o retrato em ~5 ms.
        """
        try:
            proc = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except OSError:
            return None
        try:
            if proc.stdout is None:
                return None
            ready, _, _ = select.select([proc.stdout], [], [], self.timeout)
            if not ready:
                return None
            return proc.stdout.readline() or None
        except (OSError, ValueError):
            return None
        finally:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=0.5)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except (OSError, subprocess.SubprocessError):
                    pass
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass

    # -- leitura --------------------------------------------------------
    def windows(self) -> List[WindowInfo]:
        now = time.monotonic()
        with self._lock:
            if self._cache is not None and (now - self._cache_at) < self.cache_ttl:
                return list(self._cache)
        first = self._subscribe_first_line([self.binary, "subscribe", "windows"])
        found: List[WindowInfo] = []
        if first:
            try:
                payload = json.loads(first)
                for item in payload.get("data", []):
                    if isinstance(item, dict):
                        found.append(WindowInfo.from_json(item))
            except (ValueError, AttributeError):
                found = []
        with self._lock:
            self._cache = found
            self._cache_at = now
        return list(found)

    def invalidate(self) -> None:
        with self._lock:
            self._cache = None
            self._cache_at = 0.0

    def find_xwayland(self, display: str) -> Optional[WindowInfo]:
        want_title = f"Xwayland on {display}"
        candidates = [w for w in self.windows() if w.app_id == XWAYLAND_APP_ID]
        for window in candidates:
            if window.title == want_title:
                return window
        for window in candidates:
            if window.title.endswith(display):
                return window
        return None

    # -- ações ----------------------------------------------------------
    def adopt(self, window: WindowInfo) -> bool:
        """Esconde a janela do Xwayland quando não há diálogo mapeado.

        Quando o Umbriel marca a janela como ``minimizable``, usa
        ``window-minimize <id>`` — não rouba o foco do usuário e não polui o
        scratchpad ``default``. Caso contrário, recai em
        ``window-toggle-scratchpad``.
        """
        if not self.available:
            return False
        if not window.visible and (window.minimized or window.scratchpad):
            return True
        if window.minimizable and window.id:
            moved = self.msg("window-minimize", window.id)
            if not moved:
                return False
            self.invalidate()
            after = self.find_xwayland(self._display_of(window))
            if after is not None:
                return bool(after.minimized) or not after.visible
            return False
        if not window.focused:
            self.msg("window-focus", window.id)
            time.sleep(0.05)
        if window.scratchpad:
            moved = self.msg("scratchpad-toggle")
        else:
            moved = self.msg("window-toggle-scratchpad")
        if not moved:
            return False
        self.invalidate()
        after = self.find_xwayland(self._display_of(window))
        if after is not None:
            return bool(after.scratchpad) and not after.visible
        return False

    def reveal(self, window: WindowInfo) -> bool:
        if not self.available:
            return False
        if window.visible:
            return True
        if window.minimized:
            ok = self.msg("window-focus", window.id)
        elif window.scratchpad:
            others = [
                w
                for w in self.windows()
                if w.id != window.id and w.scratchpad == window.scratchpad
            ]
            if others:
                # Toggle afetaria as outras janelas: revelar só a nossa.
                ok = self.msg("window-focus", window.id)
            else:
                ok = self.msg("scratchpad-toggle")
        else:
            ok = self.msg("window-focus", window.id)
        if not ok:
            return False
        self.invalidate()
        time.sleep(0.05)
        after = self.find_xwayland(self._display_of(window))
        return bool(after and after.visible)

    def conceal(self, window: WindowInfo) -> bool:
        if not self.available:
            return False
        if not window.visible:
            return True
        current = self.find_xwayland(self._display_of(window)) or window
        return self.adopt(current)

    # -- ajudantes ------------------------------------------------------
    @staticmethod
    def _display_of(window: WindowInfo) -> str:
        title = window.title
        marker = "Xwayland on "
        if marker in title:
            return title.split(marker, 1)[1].strip()
        return ""

    def describe(self) -> str:
        return f"{self.name} (subscribe windows + msg)"


def detect(prefer: Optional[str] = None) -> Compositor:
    """Escolhe o adaptador a partir do que existe de fato no sistema.

    ``prefer`` aceita ``umbriel`` ou ``none``/``null`` para forçar (usado em
    testes e em ``advbrctl``).
    """
    choice = (prefer or "").strip().lower()
    if choice in ("none", "null", "nulo", "sem-ipc"):
        return NullCompositor()
    if choice == "umbriel":
        return UmbrielCompositor()
    if shutil.which("umbriel"):
        return UmbrielCompositor()
    return NullCompositor()


__all__ = [
    "DEFAULT_SCRATCHPAD",
    "XWAYLAND_APP_ID",
    "WindowInfo",
    "Compositor",
    "NullCompositor",
    "UmbrielCompositor",
    "detect",
]
