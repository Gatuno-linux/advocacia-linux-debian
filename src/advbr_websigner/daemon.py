"""Daemon de sessão: um assinador vivo, um socket privado, limites explícitos.

Correções da auditoria que vivem neste arquivo (itens 3, 6, 9, 12, 14, 15, 16,
17): instância única por ``flock``, socket ``0600`` em diretório ``0700`` com
verificação de ``SO_PEERCRED``, limite de clientes e de threads, sem repetição
automática de operação não idempotente, encerramento previsível de subprocessos,
watchdog que não faz varredura de processos quando há cliente conectado e
política explícita para "operação em andamento" no encerramento.

Ciclo de vida:

1. ``run_daemon`` adquire a trava (``flock`` não bloqueante) — segunda instância
   sai com código 0 sem tocar em nada;
2. garante o runtime privado, remove socket obsoleto **somente** se for nosso e
   for socket, faz ``bind`` e ``chmod 0600``;
3. aceita conexões uma a uma, recusando peer de outro uid;
4. cada cliente é atendido por uma thread (até ``MAX_CLIENTS``) e as requisições
   são serializadas por ``request_lock``, porque o protocolo do assinador é
   sequencial no mesmo processo;
5. o watchdog encerra por inatividade (``ADVBR_IDLE_TIMEOUT``, padrão 600 s) ou
   após ``ADVBR_NO_FIREFOX_GRACE`` sem Firefox e sem cliente;
6. o encerramento espera a requisição em curso terminar (``SHUTDOWN_WAIT``) e só
   então derruba WM, Xwayland e assinador.

O arquivo de trava **não** é removido no encerramento: apagar o inode de uma
trava ``flock`` abre a janela clássica em que duas instâncias pegam inodes
diferentes e ambas se consideram únicas.

Nada aqui lê, guarda ou registra PIN: o cache é do próprio componente
proprietário, dentro do processo dele. O daemon só mantém o processo vivo.
"""

from __future__ import annotations

import atexit
import fcntl
import json
import os
import select
import signal
import socket
import sys
import threading
import time
from typing import Dict, List, Optional

from . import __version__, protocol
from .backend import (
    Backend,
    choose_backend,
    component_summary,
)
from .channel import DeliveryState, ResponseTimeout, SignerProcess
from .compositor import Compositor, detect as detect_compositor
from .diag import get_logger
from .display import XwaylandSession, allocate_display, is_display_in_use
from .errors import (
    BackendIndeterminate,
    BackendNotConfigured,
    BackendUnavailable,
    DisplayUnavailable,
    FramingError,
    ProtocolError,
    SecurityError,
)
from .framing import (
    HEADER_SIZE as FRAME_HEADER_SIZE,
    max_outbound,
    recv_frame,
    send_frame,
)
from .lifecycle import (
    CancelReason,
    QueueFull,
    RequestFactory,
    RequestState,
    peer_closed,
    wait_for_slot,
)
from .paths import (
    bool_from_env,
    ensure_log_dir,
    ensure_runtime_dir,
    find_components_dir,
    float_from_env,
    int_from_env,
    lock_path,
    admin_socket_path,
    socket_path,
    validate_component,
)
from .security import (
    harden_umask,
    open_lock_file,
    refuse_symlink,
    require_same_user,
    unlink_if_owned,
)
from .xwm import MiniWindowManager

#: Tempo máximo de espera de resposta para comandos sem UI.
NO_UI_TIMEOUT = 20.0

#: Espera inicial de um comando que abre interface.
UI_TIMEOUT = 120.0

#: Quanto renovar cada vez que houver diálogo mapeado (espera humana).
HUMAN_EXTENSION = 60.0

#: Teto absoluto da espera de um único comando, com prorrogações.
MAX_TOTAL_WAIT = 600.0

#: Conexões simultâneas aceitas. Duas extensões por perfil já ocupam duas; o
#: teto existe para um cliente defeituoso não consumir threads sem fim.
MAX_CLIENTS = 8

#: Backlog do socket (mesmo valor do wrapper 1.x).
LISTEN_BACKLOG = 16

#: Intervalo do watchdog com cliente conectado (só aritmética, sem /proc).
WATCHDOG_INTERVAL = 2.0

#: Intervalo do watchdog quando não há cliente: aí sim vale olhar o Firefox.
WATCHDOG_INTERVAL_NO_CLIENT = 1.0

#: Tempo que uma conexão pode ficar muda antes de ser encerrada.
CLIENT_IDLE_TIMEOUT = 300.0

#: Tempo máximo que o encerramento espera uma requisição em curso.
SHUTDOWN_WAIT = 15.0

#: Chave das mensagens de controle (``advbrctl``).
CTL_KEY = "advbr_ctl"

#: Prazo absoluto de uma requisição desde a entrada na fila (A1). Cobre o pior
#: caso de uma operação interativa legítima (``MAX_TOTAL_WAIT``); o que passa
#: disso é trabalho que o cliente já abandonou.
QUEUE_TIMEOUT = 600.0

#: Quantas requisições podem estar na fila ao mesmo tempo. Igual ao teto de
#: conexões: não há como ter mais pedidos do que clientes.
MAX_PENDING = MAX_CLIENTS


def queue_timeout() -> float:
    """Prazo de fila efetivo (``ADVBR_QUEUE_TIMEOUT`` sobrepõe o padrão)."""
    value = float_from_env("ADVBR_QUEUE_TIMEOUT", QUEUE_TIMEOUT)
    return value if value > 0 else QUEUE_TIMEOUT


class WakePipe:
    """Par de descritores para acordar ``select`` sem tocar no socket.

    Necessário desde a correção de M1: o socket herdado do systemd não pode
    receber ``shutdown()`` (o systemd continua dono dele e a próxima conexão
    encontraria ``ECONNREFUSED``). Quem interrompe o laço agora é este pipe.
    """

    def __init__(self) -> None:
        self.read_fd, self.write_fd = os.pipe()
        os.set_blocking(self.read_fd, False)
        os.set_blocking(self.write_fd, False)

    def wake(self) -> None:
        try:
            os.write(self.write_fd, b"x")
        except OSError:  # pragma: no cover - pipe cheio ou fechado
            pass

    def drain(self) -> None:
        try:
            while os.read(self.read_fd, 4096):
                pass
        except OSError:
            pass

    def close(self) -> None:
        for fd in (self.read_fd, self.write_fd):
            try:
                os.close(fd)
            except OSError:
                pass


def ui_timeout() -> float:
    """Espera de um comando com UI (``ADVBR_UI_TIMEOUT`` sobrepõe o padrão)."""
    return float_from_env("ADVBR_UI_TIMEOUT", UI_TIMEOUT)


def no_ui_timeout() -> float:
    """Espera de um comando sem UI (``ADVBR_NO_UI_TIMEOUT``)."""
    return float_from_env("ADVBR_NO_UI_TIMEOUT", NO_UI_TIMEOUT)


class ClientSlot:
    """Contador de clientes com semáforo, para o limite ser real."""

    def __init__(self, limit: int = MAX_CLIENTS) -> None:
        self._sem = threading.BoundedSemaphore(limit)
        self._lock = threading.Lock()
        self.active = 0
        self.refused = 0

    def acquire(self) -> bool:
        if not self._sem.acquire(blocking=False):
            with self._lock:
                self.refused += 1
            return False
        with self._lock:
            self.active += 1
        return True

    def release(self) -> None:
        with self._lock:
            self.active = max(0, self.active - 1)
        try:
            self._sem.release()
        except ValueError:  # pragma: no cover - release sem acquire
            pass

    def snapshot(self) -> Dict[str, int]:
        with self._lock:
            return {"ativos": self.active, "recusados": self.refused}


def close_listening(server: Optional[socket.socket], owned: bool = True) -> None:
    """Fecha o socket de escuta sem estragar o socket de outro dono (M1).

    Em socket **nosso**, ``shutdown(SHUT_RDWR)`` antes de ``close()`` acorda um
    ``accept()`` bloqueado. No socket **herdado do systemd** isso é proibido: o
    systemd continua dono do inode e a próxima conexão encontraria
    ``ECONNREFUSED`` (foi o que a auditoria reproduziu com descritores
    duplicados). Para esse caso só o descritor local é fechado; quem acorda o
    laço é o :class:`WakePipe`, e o caminho do socket fica intacto.
    """
    if server is None:
        return
    if owned:
        try:
            server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    try:
        server.close()
    except OSError:
        pass


def process_running(name: str, uid: Optional[int] = None) -> bool:
    """``True`` se existe processo com ``comm`` igual a ``name`` para ``uid``.

    Lê ``/proc`` diretamente: não gera ``fork``/``exec`` a cada verificação, que
    era o custo escondido do ``pgrep`` no laço periódico do wrapper original.
    """
    want_uid = os.geteuid() if uid is None else uid
    try:
        entries = os.listdir("/proc")
    except OSError:  # pragma: no cover - /proc ausente
        return True
    encoded = name.encode()
    for entry in entries:
        if not entry.isdigit():
            continue
        base = "/proc/" + entry
        try:
            with open(base + "/comm", "rb") as handle:
                if handle.read().strip() != encoded:
                    continue
            if os.stat(base).st_uid == want_uid:
                return True
        except OSError:
            continue
    return False


class _FixedBackend(Backend):
    """Backend com comando fixo — usado por testes e por ``--backend-cmd``."""

    name = "fixo"

    def __init__(self, cmd: List[str]) -> None:
        self._cmd = list(cmd)

    def argv(self, extra_args, display):
        return self._cmd + list(extra_args)

    def env(self, display: Optional[str] = None, auth_path: Optional[str] = None):
        env: Dict[str, str] = {}
        if display:
            env["DISPLAY"] = display
        if auth_path:
            env["XAUTHORITY"] = auth_path
        return env


def _error_code(response: bytes) -> Optional[str]:
    """Código de erro do próprio projeto dentro de uma resposta, se houver."""
    try:
        value = json.loads(response.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(value, dict):
        return None
    code = str(value.get("code", ""))
    return code if code.startswith("advbr_") else None


class WebSignerDaemon:
    """Estado e comportamento do daemon de sessão."""

    def __init__(
        self,
        extra_args: Optional[List[str]] = None,
        backend_kind: Optional[str] = None,
        components: Optional[str] = None,
        compositor: Optional[Compositor] = None,
        idle_timeout: Optional[float] = None,
        no_firefox_grace: Optional[float] = None,
        backend_cmd: Optional[List[str]] = None,
        suppress_ui: bool = False,
        component: str = "websigner",
    ) -> None:
        self.extra_args = list(extra_args or [])
        # M3: componente inválido falha aqui, antes de existir socket ou trava.
        self.component = validate_component(component or "websigner")
        self.backend_kind = backend_kind
        self.components = components if components is not None else find_components_dir()
        self.compositor = compositor if compositor is not None else detect_compositor()
        self.idle_timeout = (
            idle_timeout
            if idle_timeout is not None
            else float(int_from_env("ADVBR_IDLE_TIMEOUT", 600))
        )
        self.no_firefox_grace = (
            no_firefox_grace
            if no_firefox_grace is not None
            else float(int_from_env("ADVBR_NO_FIREFOX_GRACE", 5))
        )
        self.backend_cmd = backend_cmd
        self.suppress_ui = suppress_ui or bool_from_env("ADVBR_SUPPRESS_UI")
        #: ``display`` (padrão) usa Xwayland dedicado; ``direct`` deixa o
        #: componente falar com o compositor; ``off`` recusa comandos com UI.
        self.ui_mode = os.environ.get("ADVBR_UI_MODE", "display").strip().lower() or "display"
        if self.suppress_ui:
            self.ui_mode = "off"

        self.stop_event = threading.Event()
        self.request_lock = threading.Lock()
        self.clients = ClientSlot()
        self.started_at = time.monotonic()
        self.last_activity = time.monotonic()

        self.bg: Optional[SignerProcess] = None
        self.ui: Optional[SignerProcess] = None
        self.xwayland: Optional[XwaylandSession] = None
        self.wm: Optional[MiniWindowManager] = None
        self.display: Optional[str] = None

        self._window_thread: Optional[threading.Thread] = None
        self._window_guard = threading.Lock()
        self._shutdown_lock = threading.Lock()
        self._teardown_done = False
        self._ui_lock = threading.RLock()
        self._bg_lock = threading.RLock()
        self._summary_cache: Optional[tuple] = None
        self.server: Optional[socket.socket] = None
        self.admin_server: Optional[socket.socket] = None
        self._log = get_logger()
        # A1: fila com ciclo de vida explícito por requisição.
        self.requests = RequestFactory(queue_timeout())
        # A3: estado desejado da janela; o último pedido prevalece.
        self._window_target: Optional[bool] = None
        self._ui_generation = 0
        # M1: interrupção do laço sem mexer no socket herdado do systemd.
        self._wake = WakePipe()

    # ------------------------------------------------------------------
    # Backends
    # ------------------------------------------------------------------
    def _make_process(self, key: str, display_env: Optional[Dict[str, str]]) -> SignerProcess:
        if self.backend_cmd:
            backend: Backend = _FixedBackend(self.backend_cmd)
        else:
            backend = choose_backend(self.backend_kind, self.components, key=key)
        return SignerProcess(backend, self.extra_args, display_env)

    def _ensure_bg(self) -> SignerProcess:
        with self._bg_lock:
            if self.bg is None:
                self.bg = self._make_process(self.component, None)
            self.bg.ensure()
            return self.bg

    def _ensure_ui(self) -> SignerProcess:
        """Sobe Xwayland, WM e o assinador com UI. Um único processo.

        Em ``ui_mode=direct`` o componente é executado sem display X dedicado:
        é o modo para quando o próprio componente desenha em Wayland. Em
        ``off`` todo comando com UI falha com erro explícito.
        """
        if self.ui_mode == "off":
            raise DisplayUnavailable("interface gráfica desativada por configuração")
        if self.ui_mode == "direct":
            with self._ui_lock:
                if self.ui is None or not self.ui.alive():
                    self.ui = self._make_process(self.component, None)
                    self.ui.ensure()
                return self.ui
        with self._ui_lock:
            if self.ui is None or not self.ui.alive():
                self._teardown_ui_locked()
                self._start_xwayland_locked()
                display_env = self.xwayland.client_env() if self.xwayland else None
                self.ui = self._make_process(self.component, display_env)
                self.ui.ensure()
                self._schedule_window_sync(hide=True)
            return self.ui

    def _start_xwayland_locked(self) -> None:
        number = allocate_display()
        if number is None:
            raise DisplayUnavailable(
                "nenhum display livre na faixa reservada (todos em uso); "
                "encerre a sessão concorrente ou ajuste ADVBR_DISPLAY_RANGE"
            )
        if is_display_in_use(number):  # pragma: no cover - corrida improvável
            raise DisplayUnavailable(f"display :{number} ocupado por outro processo")
        with self._window_guard:
            self._ui_generation += 1
        session = XwaylandSession(number, ensure_runtime_dir())
        session.start()
        self.xwayland = session
        self.display = session.display
        self.wm = MiniWindowManager(
            display=session.display,
            auth_path=session.auth_path,
            on_change=self._on_windows_changed,
        ).start()
        self._log.info("Xwayland %s pronto (Xauthority próprio)", session.display)

    def _teardown_ui_locked(self) -> None:
        with self._window_guard:
            self._ui_generation += 1
            self._window_target = None
        if self.ui is not None:
            self.ui.close()
            self.ui = None
        if self.wm is not None:
            self.wm.stop()
            self.wm = None
        if self.xwayland is not None:
            self.xwayland.stop()
            self.xwayland = None
        self.display = None

    def _teardown_ui(self) -> None:
        with self._ui_lock:
            self._teardown_ui_locked()

    # ------------------------------------------------------------------
    # Janela: esconder/mostrar conforme diálogo mapeado
    # ------------------------------------------------------------------
    def _on_windows_changed(self, count: int) -> None:
        """Chamado no laço do WM. Só agenda: IPC de compositor é caro aqui."""
        self._schedule_window_sync(hide=(count == 0))

    def _schedule_window_sync(self, hide: bool) -> None:
        """Registra o estado desejado da janela; o último pedido vence (A3).

        O defeito antigo: se uma sincronização estivesse em curso, o pedido novo
        era **descartado** — e a janela ficava escondida quando precisava
        aparecer (diálogo de PIN) ou visível quando devia sumir. Aqui o pedido
        nunca é descartado: ele substitui o alvo, e o laço aplica o alvo atual
        depois do intervalo de coalescência, repetindo enquanto houver pedido
        novo. O laço só termina quando não há alvo pendente.
        """
        with self._window_guard:
            self._window_target = hide
            if self._window_thread is not None and self._window_thread.is_alive():
                return
            self._window_thread = threading.Thread(
                target=self._window_loop, name="advbr-window", daemon=True
            )
            self._window_thread.start()

    def _window_loop(self) -> None:
        while True:
            with self._window_guard:
                target = self._window_target
                self._window_target = None
                generation = self._ui_generation
                if target is None:
                    self._window_thread = None
                    return
            try:
                # Coalescência: o Avalonia mapeia/desmapeia em série. Se o alvo
                # mudar nesse intervalo, o próximo ciclo aplica o novo estado.
                time.sleep(0.15)
                self._sync_window(target, generation)
            except Exception as error:  # pragma: no cover - IPC de terceiro
                self._log.debug("sincronização de janela falhou: %s", error)

    def _sync_window(self, hide: bool, generation: Optional[int] = None) -> None:
        compositor = self.compositor
        if not getattr(compositor, "available", False) or not self.display:
            return
        if generation is not None and generation != self._ui_generation:
            # A sessão gráfica mudou durante o IPC: esta tarefa é de outro
            # Xwayland e não pode mexer na janela da sessão nova.
            self._log.debug("sincronização descartada: sessão gráfica mudou")
            return
        display = self.display
        window = compositor.find_xwayland(display)
        with self._window_guard:
            if display != self.display or (generation is not None and generation != self._ui_generation):
                return
            if self._window_target is not None:
                return
        if window is None:
            return
        if hide:
            if window.visible:
                compositor.conceal(window)
            elif not window.scratchpad:
                compositor.adopt(window)
        else:
            compositor.reveal(window)

    # ------------------------------------------------------------------
    # Requisições
    # ------------------------------------------------------------------
    def _human_extension(self) -> Optional[float]:
        """Segundos extras **somente** se houver diálogo mapeado na tela."""
        if self.wm is None or not self.wm.anything_mapped():
            return None
        self._schedule_window_sync(hide=False)
        return HUMAN_EXTENSION

    def _deliver(self, process, raw, context):
        if context is None:
            return process.send(raw)
        ticket, conn = context

        def permitted():
            reason = None
            if self.stop_event.is_set():
                reason = CancelReason.STOPPING
            elif ticket.expired:
                reason = CancelReason.EXPIRED
            elif peer_closed(conn):
                reason = CancelReason.CLIENT_GONE
            if reason is not None:
                ticket.cancel(reason)
            return reason is None

        # Também conferir depois de ensure() e da espera por espaço no pipe.
        if not permitted():
            return DeliveryState.NOT_SENT
        state = process.send(raw, permitted=permitted)
        if state is not DeliveryState.NOT_SENT:
            ticket.start_delivery()
            if state is DeliveryState.SENT:
                ticket.delivered()
        return state

    def _respond_no_ui(self, raw: bytes, context=None) -> Optional[bytes]:
        """Comando sem UI: idempotente, então pode repetir uma vez."""
        for attempt in (1, 2):
            try:
                with self._bg_lock:
                    process = self._ensure_bg()
                    state = self._deliver(process, raw, context)
                    if context and context[0].cancellation:
                        return protocol.error_frame(protocol.CODE_NOT_DELIVERED)
                    if state is DeliveryState.NOT_SENT:
                        self._log.warn(
                            "entrega não iniciada (%s), tentativa %d",
                            process.backend.name,
                            attempt,
                        )
                        self._drop_bg()
                        continue
                    if state is DeliveryState.PARTIAL:
                        self._drop_bg()
                        return protocol.error_frame(protocol.CODE_INDETERMINATE)
                    response = process.receive(no_ui_timeout())
                    if len(response) > max_outbound():
                        self._log.error(
                            "resposta de %d bytes excede o limite do navegador",
                            len(response),
                        )
                        self._drop_bg()
                        return protocol.error_frame(
                            protocol.CODE_PROTOCOL,
                            "resposta do assinador excede o limite do navegador",
                        )
                    return response
            except (ResponseTimeout, BackendIndeterminate, BackendUnavailable, BackendNotConfigured) as error:
                self._log.warn("sem resposta a comando sem UI: %s", error)
                self._drop_bg()
                if attempt == 2:
                    return protocol.error_frame(protocol.CODE_INDETERMINATE, str(error))
        return protocol.error_frame(protocol.CODE_NOT_DELIVERED)

    def _drop_bg(self) -> None:
        with self._bg_lock:
            if self.bg is not None:
                self.bg.close()
                self.bg = None

    def _respond_ui(self, raw: bytes, context=None) -> bytes:
        """Comando com UI/token: **uma** entrega, sem repetição automática."""
        try:
            process = self._ensure_ui()
        except (DisplayUnavailable, BackendNotConfigured, BackendUnavailable) as error:
            code = (
                protocol.CODE_DISPLAY
                if isinstance(error, DisplayUnavailable)
                else protocol.CODE_BACKEND_MISSING
            )
            self._log.error("não foi possível preparar a UI: %s", error)
            return protocol.error_frame(code, str(error))

        state = self._deliver(process, raw, context)
        if context and context[0].cancellation:
            return protocol.error_frame(protocol.CODE_NOT_DELIVERED, context[0].reason)
        if state is DeliveryState.NOT_SENT:
            self._log.error("comando não entregue ao assinador; nada foi executado")
            return protocol.error_frame(
                protocol.CODE_NOT_DELIVERED,
                "entrega não iniciada em " + process.backend.name,
            )

        if state is DeliveryState.PARTIAL:
            self._teardown_ui()
            return protocol.error_frame(protocol.CODE_INDETERMINATE)
        budget = {"extra": 0.0}
        base_timeout = ui_timeout()

        def extend() -> Optional[float]:
            if budget["extra"] >= (MAX_TOTAL_WAIT - base_timeout):
                return None
            extra = self._human_extension()
            if extra:
                budget["extra"] += extra
                self._log.debug("aguardando interação do usuário (+%.0fs)", extra)
            return extra

        try:
            response = process.receive(base_timeout, extend=extend)
        except (ResponseTimeout, BackendIndeterminate, BackendUnavailable) as error:
            self._log.error("resultado indeterminado (%s); encerrando o assinador", error)
            self._teardown_ui()
            return protocol.error_frame(protocol.CODE_INDETERMINATE, str(error))
        finally:
            if self.wm is not None and not self.wm.anything_mapped():
                self._schedule_window_sync(hide=True)
        if len(response) > max_outbound():
            self._log.error(
                "resposta de %d bytes excede o limite do navegador", len(response)
            )
            self._teardown_ui()
            return protocol.error_frame(
                protocol.CODE_PROTOCOL,
                "resposta do assinador excede o limite do navegador",
            )
        return response

    def handle_request(self, raw: bytes, context=None) -> Optional[bytes]:
        """Classifica, entrega e devolve a resposta para o cliente.

        Nenhuma exceção de enquadramento escapa daqui (A2): resposta ilegível
        do assinador vira erro ``advbr_indeterminate`` e o canal é descartado,
        porque um quadro fora de sincronia contamina tudo o que vier depois.
        """
        self.last_activity = time.monotonic()
        try:
            command = protocol.classify(raw)
        except ProtocolError as error:
            self._log.warn("mensagem recusada: %s", error)
            return protocol.error_frame(protocol.CODE_PROTOCOL, str(error))

        try:
            if command.idempotent:
                return self._respond_no_ui(raw, context)
            return self._respond_ui(raw, context)
        except FramingError as error:
            self._log.error("resposta inválida do assinador: %s", error)
            self._drop_bg()
            self._teardown_ui()
            return protocol.error_frame(protocol.CODE_INDETERMINATE, str(error))
        except (BackendUnavailable, BackendNotConfigured) as error:
            self._log.error("backend indisponível: %s", error)
            return protocol.error_frame(protocol.CODE_BACKEND_MISSING, str(error))
        except OSError as error:  # pragma: no cover - pipe/processo
            self._log.error("falha de comunicação com o assinador: %s", error)
            self._drop_bg()
            return protocol.error_frame(protocol.CODE_INDETERMINATE, str(error))

    def handle_control(self, action: str) -> bytes:
        """Mensagens de controle do ``advbrctl`` (nunca tocam no token)."""
        if action == "ping":
            return json.dumps({"ok": True, "versao": __version__}).encode("utf-8")
        if action == "status":
            return json.dumps(self.metrics(), ensure_ascii=False, sort_keys=True).encode("utf-8")
        if action == "shutdown":
            self._log.info("encerramento pedido por advbrctl")
            self.request_stop()
            close_listening(self.server)
            threading.Thread(target=self.shutdown, name="advbr-stop", daemon=True).start()
            return json.dumps({"ok": True}).encode("utf-8")
        return protocol.error_frame(protocol.CODE_PROTOCOL, "ação desconhecida")

    # ------------------------------------------------------------------
    # Métricas (sem dado pessoal)
    # ------------------------------------------------------------------
    def _component_summary_cached(self) -> Dict[str, object]:
        now = time.monotonic()
        if self._summary_cache is not None and (now - self._summary_cache[0]) < 15.0:
            return self._summary_cache[1]  # type: ignore[return-value]
        summary = component_summary(self.components)
        self._summary_cache = (now, summary)
        return summary

    def metrics(self) -> Dict[str, object]:
        rss_kb = None
        try:
            with open("/proc/self/status", "r", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("VmRSS:"):
                        rss_kb = int(line.split()[1])
                        break
        except OSError:  # pragma: no cover
            pass
        return {
            "pid": os.getpid(),
            "versao": __version__,
            "uptime_s": round(time.monotonic() - self.started_at, 1),
            "ocioso_s": round(time.monotonic() - self.last_activity, 1),
            "clientes": self.clients.snapshot(),
            "threads": threading.active_count(),
            "fds": self._count_fds(),
            "rss_kb": rss_kb,
            "display": self.display,
            "ui_mode": self.ui_mode,
            "compositor": self.compositor.describe(),
            "backend_ui": self.ui.describe() if self.ui else None,
            "backend_sem_ui": self.bg.describe() if self.bg else None,
            "janelas_mapeadas": self.wm.mapped_count() if self.wm else 0,
            "componentes": self._component_summary_cached(),
            "idle_timeout_s": self.idle_timeout,
            "sem_firefox_s": self.no_firefox_grace,
            "max_clientes": MAX_CLIENTS,
            "uid": os.geteuid(),
            "componente": self.component,
        }

    @staticmethod
    def _count_fds() -> int:
        try:
            return len(os.listdir("/proc/self/fd"))
        except OSError:  # pragma: no cover
            return -1

    # ------------------------------------------------------------------
    # Atendimento de clientes
    # ------------------------------------------------------------------
    def serve_client(self, conn: socket.socket, peer: tuple, admin: bool = False) -> None:
        """Atende uma conexão. ``admin`` é o canal do ``advbrctl``.

        Desde a correção de M3 há **dois** canais: o do navegador (executa
        comandos do assinador, nunca administra) e o administrativo (nunca toca
        no assinador). ``advbr_ctl`` vindo pelo canal do navegador é recusado —
        antes, a mesma mensagem podia encerrar o daemon.
        """
        pid, peer_uid, _gid = peer
        self._log.debug(
            "cliente conectado (pid %s, uid %s, canal %s)",
            pid,
            peer_uid,
            "admin" if admin else "navegador",
        )
        try:
            conn.settimeout(CLIENT_IDLE_TIMEOUT)
            while not self.stop_event.is_set():
                try:
                    raw = recv_frame(conn)
                except FramingError as error:
                    self._log.warn("enquadramento inválido do cliente: %s", error)
                    try:
                        send_frame(
                            conn, protocol.error_frame(protocol.CODE_PROTOCOL, str(error))
                        )
                    except OSError:
                        pass
                    break
                except (TimeoutError, socket.timeout):
                    self._log.debug("cliente ocioso; encerrando a conexão")
                    break
                if raw is None:
                    break
                if self._is_control(raw):
                    if not admin:
                        self._log.warn(
                            "mensagem administrativa recusada no canal do navegador"
                        )
                        try:
                            send_frame(
                                conn,
                                protocol.error_frame(
                                    protocol.CODE_PROTOCOL,
                                    "canal do navegador não administra o daemon; "
                                    "use advbrctl",
                                ),
                            )
                        except OSError:
                            break
                        continue
                    action = self._control_action(raw)
                    try:
                        send_frame(conn, self.handle_control(action))
                    except OSError:
                        break
                    continue
                if admin:
                    try:
                        send_frame(
                            conn,
                            protocol.error_frame(
                                protocol.CODE_PROTOCOL,
                                "canal administrativo não executa comandos do assinador",
                            ),
                        )
                    except OSError:
                        break
                    continue
                response = self._dispatch_request(conn, raw)
                if response is None:
                    break
                try:
                    send_frame(conn, response)
                except OSError as error:
                    self._log.warn("falha ao responder ao cliente: %s", error)
                    break
        finally:
            try:
                conn.close()
            except OSError:
                pass
            self.clients.release()
            self.last_activity = time.monotonic()

    # ------------------------------------------------------------------
    # Fila e ciclo de vida (A1)
    # ------------------------------------------------------------------
    def _dispatch_request(self, conn: socket.socket, raw: bytes) -> Optional[bytes]:
        """Enfileira, espera a vez e só então executa — reavaliando o estado.

        ``None`` significa "não há a quem responder" (cliente sumiu): a conexão
        é encerrada sem tentar escrever.
        """
        ticket = self.requests.new()
        try:
            self.requests.enter(ticket, MAX_PENDING)
        except QueueFull as error:
            self.requests.leave(ticket)
            self._log.warn("requisição recusada: %s", error)
            return protocol.error_frame(protocol.CODE_BUSY, str(error))
        try:
            reason = wait_for_slot(
                self.request_lock, ticket, self.stop_event, conn=conn
            )
            if reason is not None:
                if reason is CancelReason.CLIENT_GONE:
                    self._log.info(
                        "requisição %d abandonada: cliente desconectado antes da entrega",
                        ticket.sequence,
                    )
                    return None
                code = (
                    protocol.CODE_STOPPING
                    if reason is CancelReason.STOPPING
                    else protocol.CODE_NOT_DELIVERED
                )
                return protocol.error_frame(code, f"requisição cancelada: {ticket.reason}")
            try:
                response = self.handle_request(raw, (ticket, conn))
            finally:
                self.request_lock.release()
            if response is None:  # pragma: no cover - handle_request sempre responde
                ticket.answered()
                return None
            code = _error_code(response)
            if code == protocol.CODE_INDETERMINATE:
                ticket.indeterminate("resposta indeterminada do assinador")
            else:
                ticket.answered()
            return response
        finally:
            self.requests.leave(ticket)

    @staticmethod
    def _is_control(raw: bytes) -> bool:
        try:
            value = json.loads(raw.decode("utf-8"))
        except Exception:
            return False
        return isinstance(value, dict) and CTL_KEY in value

    @staticmethod
    def _control_action(raw: bytes) -> str:
        try:
            value = json.loads(raw.decode("utf-8"))
            return str(value.get(CTL_KEY, ""))
        except Exception:  # pragma: no cover - já validado em _is_control
            return ""

    # ------------------------------------------------------------------
    # Encerramento
    # ------------------------------------------------------------------
    def request_stop(self) -> None:
        """Pede o encerramento **sem** derrubar nada ainda.

        Quem sinaliza (watchdog, SIGHUP, SIGTERM) não pode derrubar processos:
        é o laço principal que encerra, e ele espera a requisição em curso. Sem
        essa separação, o watchdog acordado pelo próprio ``stop_event``
        derrubava o assinador no meio de uma assinatura.
        """
        self.stop_event.set()

    def shutdown(self, wait_inflight: bool = True) -> None:
        """Encerra o daemon; idempotente e com um único responsável.

        Só o primeiro chamador derruba processos. Se houver requisição em curso,
        espera até ``SHUTDOWN_WAIT`` antes de encerrar de qualquer forma.
        """
        with self._shutdown_lock:
            if self._teardown_done:
                return
            self._teardown_done = True
            self.stop_event.set()
            if wait_inflight:
                acquired = self.request_lock.acquire(timeout=SHUTDOWN_WAIT)
                if not acquired:
                    self._log.warn(
                        "requisição ainda em curso após %.0fs; encerrando de todo modo",
                        SHUTDOWN_WAIT,
                    )
                else:
                    try:
                        self._log.info("encerrando daemon (requisição concluída)")
                        self._teardown_ui()
                        self._drop_bg()
                    finally:
                        self.request_lock.release()
                    return
            self._log.info("encerrando daemon")
            self._teardown_ui()
            self._drop_bg()

    # ------------------------------------------------------------------
    # Watchdog
    # ------------------------------------------------------------------
    def watchdog_loop(self, server: Optional[socket.socket]) -> None:
        no_firefox_since: Optional[float] = None
        while not self.stop_event.is_set():
            active = self.clients.snapshot()["ativos"]
            interval = WATCHDOG_INTERVAL if active else WATCHDOG_INTERVAL_NO_CLIENT
            if self.stop_event.wait(interval):
                break
            if (time.monotonic() - self.last_activity) >= self.idle_timeout:
                self._log.info("encerrando por inatividade (%.0fs)", self.idle_timeout)
                break
            if active:
                no_firefox_since = None
                continue
            if process_running("firefox"):
                no_firefox_since = None
                continue
            if no_firefox_since is None:
                no_firefox_since = time.monotonic()
            elif (time.monotonic() - no_firefox_since) >= self.no_firefox_grace:
                self._log.info("encerrando: Firefox saiu e não há cliente")
                break
        self.request_stop()
        self._wake.wake()


# ----------------------------------------------------------------------
# Entrada do daemon
# ----------------------------------------------------------------------
def _adopt_systemd_socket() -> Optional[socket.socket]:
    """Socket vindo de ``systemd --user`` (socket activation), se houver."""
    if not os.environ.get("LISTEN_FDS"):
        return None
    try:
        listen_fds = int(os.environ.get("LISTEN_FDS", "0"))
        listen_pid = int(os.environ.get("LISTEN_PID", "0"))
    except ValueError:
        return None
    if listen_pid != os.getpid() or listen_fds < 1:
        return None
    try:
        return socket.socket(fileno=3)
    except OSError:
        return None


class _Cleanup:
    """Limpeza única, sem repetir o que já foi feito."""

    def __init__(self, daemon: WebSignerDaemon, lock_fd: int, sock_file: str, owns_socket: bool):
        self.daemon = daemon
        self.lock_fd = lock_fd
        self.sock_file = sock_file
        self.owns_socket = owns_socket
        self.admin_file: Optional[str] = None
        self.identities = {}
        self.done = False

    def __call__(self, *_args: object) -> None:
        if self.done:
            return
        self.done = True
        self.daemon.shutdown(wait_inflight=False)
        for path, identity in self.identities.items():
            try:
                st = os.lstat(path)
                if (st.st_dev, st.st_ino) == identity:
                    unlink_if_owned(path)
            except FileNotFoundError:
                pass
        # A trava permanece no disco de propósito: apagar o inode de um flock
        # cria a janela em que duas instâncias usam inodes diferentes.
        try:
            fcntl.flock(self.lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(self.lock_fd)
        except OSError:
            pass


def _bind_socket(path: str, label: str) -> socket.socket:
    """Cria socket AF_UNIX privado (0777 nunca, symlink recusado)."""
    refuse_symlink(path)
    unlink_if_owned(path)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(path)
        os.chmod(path, 0o600)
        server.listen(LISTEN_BACKLOG)
        os.set_blocking(server.fileno(), False)
    except OSError:
        try:
            server.close()
        except OSError:
            pass
        raise
    get_logger().debug("socket %s pronto em %s", label, path)
    return server


def run_daemon(
    extra_args: Optional[List[str]] = None,
    backend_kind: Optional[str] = None,
    components: Optional[str] = None,
    backend_cmd: Optional[List[str]] = None,
    compositor: Optional[str] = None,
    component: str = "websigner",
) -> int:
    """Sobe o daemon e só retorna quando ele encerra."""
    harden_umask()
    log = get_logger()

    # M4: daemon de usuário. Rodar como root significaria assinador como root e
    # arquivos de estado com dono errado — recusa explícita, sem exceção.
    if os.geteuid() == 0 and not bool_from_env("ADVBR_ALLOW_ROOT_DAEMON"):
        sys.stderr.write(
            "advbr-websigner: o daemon é de usuário e não roda como root "
            "(use ADVBR_ALLOW_ROOT_DAEMON=1 só em ambiente de teste isolado)\n"
        )
        return 2

    if bool_from_env("ADVBR_LOG_FILE"):
        try:
            log.use_file(os.path.join(ensure_log_dir(), "advbr-websigner.log"))
        except (OSError, SecurityError):
            pass

    try:
        component = validate_component(component or "websigner")
    except SecurityError as error:
        log.error("%s", error)
        return 2

    ensure_runtime_dir()
    lock_file = lock_path(component)
    sock_file = socket_path(component)
    admin_file = admin_socket_path(component)

    try:
        fd = open_lock_file(lock_file)
    except SecurityError as error:
        log.error("%s", error)
        return 1
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("outra instância já está ativa; nada a fazer")
        os.close(fd)
        return 0
    except OSError as error:  # pragma: no cover
        os.close(fd)
        log.error("não foi possível travar: %s", error)
        return 1

    daemon = WebSignerDaemon(
        extra_args=list(extra_args or []),
        backend_kind=backend_kind,
        components=components,
        backend_cmd=backend_cmd,
        compositor=detect_compositor(prefer=compositor),
        component=component,
    )

    activated = _adopt_systemd_socket()
    server: Optional[socket.socket] = None
    admin_server: Optional[socket.socket] = None
    owns_socket = False
    if activated is not None:
        server = activated
        # Socket herdado: já está em escuta e o caminho é do systemd.
        try:
            os.set_blocking(server.fileno(), False)
        except OSError:  # pragma: no cover
            pass
        log.info("socket herdado do systemd")
    else:
        try:
            server = _bind_socket(sock_file, "navegador")
            owns_socket = True
        except (OSError, SecurityError) as error:
            log.error("não foi possível abrir o socket: %s", error)
            try:
                os.close(fd)
            except OSError:
                pass
            return 1

    # Canal administrativo separado (M3). Nunca é herdado do systemd: ele é
    # sempre criado por esta instância, então dá para removê-lo com segurança.
    try:
        admin_server = _bind_socket(admin_file, "administrativo")
    except (OSError, SecurityError) as error:
        log.error("não foi possível abrir o canal administrativo: %s", error)
        close_listening(server, owned=owns_socket)
        try:
            os.close(fd)
        except OSError:
            pass
        return 1

    daemon.server = server
    daemon.admin_server = admin_server
    cleanup = _Cleanup(daemon, fd, sock_file, owns_socket)
    cleanup.admin_file = admin_file
    for path in ([admin_file, sock_file] if owns_socket else [admin_file]):
        st = os.lstat(path)
        cleanup.identities[path] = (st.st_dev, st.st_ino)
    atexit.register(cleanup)

    def _on_signal(signum, _frame) -> None:
        log.info("sinal %d recebido", signum)
        daemon.request_stop()
        daemon._wake.wake()

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        try:
            signal.signal(sig, _on_signal)
        except (OSError, ValueError):  # pragma: no cover - fora da thread principal
            pass

    watchdog = threading.Thread(
        target=daemon.watchdog_loop, args=(server,), name="advbr-watchdog", daemon=True
    )
    watchdog.start()

    log.info(
        "daemon pronto (pid %d, componente %s, socket %s, admin %s, backend %s, compositor %s)",
        os.getpid(),
        component,
        sock_file,
        admin_file,
        backend_kind or "auto",
        daemon.compositor.describe(),
    )

    def _accept_and_serve(listener: socket.socket, admin: bool) -> None:
        try:
            conn, _addr = listener.accept()
        except (BlockingIOError, InterruptedError):
            return
        except OSError as error:
            log.debug("accept falhou: %s", error)
            return
        try:
            peer = require_same_user(conn)
        except SecurityError as error:
            log.warn("%s", error)
            try:
                conn.close()
            except OSError:
                pass
            return
        if not daemon.clients.acquire():
            log.warn("limite de %d clientes atingido; conexão recusada", MAX_CLIENTS)
            try:
                conn.close()
            except OSError:
                pass
            return
        threading.Thread(
            target=daemon.serve_client,
            args=(conn, peer, admin),
            name="advbr-client",
            daemon=True,
        ).start()

    try:
        while not daemon.stop_event.is_set():
            readers = [server, admin_server, daemon._wake.read_fd]
            try:
                ready, _, _ = select.select(readers, [], [], 1.0)
            except InterruptedError:  # pragma: no cover - sinal
                continue
            except (OSError, ValueError) as error:  # pragma: no cover - fd fechado
                log.debug("select encerrou: %s", error)
                break
            if daemon._wake.read_fd in ready:
                daemon._wake.drain()
                if daemon.stop_event.is_set():
                    break
            if server in ready:
                _accept_and_serve(server, admin=False)
            if admin_server in ready:
                _accept_and_serve(admin_server, admin=True)
    finally:
        daemon.shutdown()
        close_listening(server, owned=owns_socket)
        close_listening(admin_server, owned=True)
        watchdog.join(timeout=2.0)
        cleanup()
        daemon._wake.close()
    return 0


__all__ = [
    "WebSignerDaemon",
    "ClientSlot",
    "run_daemon",
    "process_running",
    "close_listening",
    "NO_UI_TIMEOUT",
    "UI_TIMEOUT",
    "ui_timeout",
    "no_ui_timeout",
    "MAX_CLIENTS",
]
