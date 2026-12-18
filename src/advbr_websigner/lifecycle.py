"""Ciclo de vida explícito de uma requisição (auditoria A1).

O defeito que este módulo corrige: o daemon lia a mensagem, ficava esperando
``request_lock`` e, depois de obter a trava, executava **sem reavaliar** se o
pedido já tinha expirado, se o daemon estava encerrando ou se o cliente havia
desconectado. Resultado: o assinador recebia trabalho que já não interessava a
ninguém — e, se fosse assinatura, gastava PIN do usuário.

Estados (na ordem em que podem acontecer):

``RECEIVED``          quadro lido do cliente, ainda fora da fila
``QUEUED``            esperando a vez de falar com o assinador
``CANCELLED``         abandonada **antes** de qualquer byte ir ao assinador
``DELIVERY_STARTED``  primeiro byte da requisição já foi escrito
``DELIVERED``         quadro completo entregue ao assinador
``ANSWERED``          resposta recebida e devolvida ao cliente
``INDETERMINATE``     entregue e sem resposta: pode ter executado

A regra de ouro: **cancelar só é possível antes de ``DELIVERY_STARTED``**. A
partir dali a única saída honesta é ``INDETERMINATE`` — não existe promessa de
cancelar operação que já chegou ao hardware.
"""

from __future__ import annotations

import itertools
import os
import select
import socket
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from .diag import get_logger


class RequestState(str, Enum):
    """Estados observáveis de uma requisição."""

    RECEIVED = "recebida"
    QUEUED = "na_fila"
    CANCELLED = "cancelada"
    DELIVERY_STARTED = "entrega_iniciada"
    DELIVERED = "entregue"
    ANSWERED = "respondida"
    INDETERMINATE = "indeterminada"

    def __str__(self) -> str:  # pragma: no cover - conveniência de log
        return self.value


class CancelReason(str, Enum):
    """Por que uma requisição foi abandonada antes da entrega."""

    STOPPING = "daemon encerrando"
    EXPIRED = "prazo na fila esgotado"
    CLIENT_GONE = "cliente desconectado"
    SHUTDOWN = "encerramento solicitado"
    LIMIT = "limite de requisições pendentes"

    def __str__(self) -> str:  # pragma: no cover
        return self.value


class QueueFull(RuntimeError):
    """Não há vaga para mais uma requisição pendente."""


def peer_closed(conn: socket.socket) -> bool:
    """``True`` se o cliente já fechou a conexão (sem bloquear).

    Usa ``MSG_PEEK`` porque ele **não consome** a próxima mensagem do cliente:
    se o cliente mandou um segundo pedido antes de sumir, os bytes continuam lá.
    Um ``recv`` normal devolveria o quadro e o perderíamos.
    """
    try:
        readable, _, _ = select.select([conn], [], [], 0)
    except (OSError, ValueError):
        return True
    if not readable:
        return False
    try:
        data = conn.recv(1, socket.MSG_PEEK)
    except (BlockingIOError, InterruptedError):
        return False
    except (ConnectionResetError, OSError):
        return True
    return not data


def process_start_time(pid: int) -> Optional[float]:
    """Instante de criação do processo (campo 22 de ``/proc/<pid>/stat``).

    Usado pelos testes para distinguir processos de sessões diferentes com o
    mesmo nome, sem depender de comparação de linha de comando.
    """
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            raw = handle.read()
    except OSError:
        return None
    # O nome do processo pode conter parênteses e espaços; o campo 22 é medido
    # a partir do último ')'.
    try:
        tail = raw[raw.rindex(b")") + 2 :].split()
        return float(tail[19]) / 100.0  # starttime em tiques desde o boot
    except (IndexError, ValueError):  # pragma: no cover - /proc exótico
        return None


@dataclass
class RequestTicket:
    """Identidade e cronômetro de uma requisição."""

    sequence: int
    received_at: float
    queue_deadline: float
    state: RequestState = RequestState.RECEIVED
    reason: str = ""
    cancellation: Optional[CancelReason] = None
    history: list = field(default_factory=list)

    # -- transições -----------------------------------------------------
    def queue(self) -> None:
        if self.state is RequestState.RECEIVED:
            self._move(RequestState.QUEUED)

    def cancel(self, reason: CancelReason, detail: str = "") -> bool:
        """Cancela **somente** antes da entrega. Devolve se cancelou."""
        if self.state not in (RequestState.RECEIVED, RequestState.QUEUED):
            return False
        self.cancellation = reason
        self.reason = detail or str(reason)
        self._move(RequestState.CANCELLED)
        return True

    def start_delivery(self) -> bool:
        if self.state is not RequestState.QUEUED:
            return False
        self._move(RequestState.DELIVERY_STARTED)
        return True

    def delivered(self) -> None:
        if self.state is RequestState.DELIVERY_STARTED:
            self._move(RequestState.DELIVERED)

    def answered(self) -> None:
        if self.state in (
            RequestState.DELIVERY_STARTED,
            RequestState.DELIVERED,
            RequestState.QUEUED,
        ):
            self._move(RequestState.ANSWERED)

    def indeterminate(self, detail: str = "") -> None:
        if self.state in (
            RequestState.DELIVERY_STARTED,
            RequestState.DELIVERED,
        ):
            self.reason = detail
            self._move(RequestState.INDETERMINATE)

    # -- consultas ------------------------------------------------------
    @property
    def expired(self) -> bool:
        return time.monotonic() >= self.queue_deadline

    @property
    def touched_backend(self) -> bool:
        return self.state in (
            RequestState.DELIVERY_STARTED,
            RequestState.DELIVERED,
            RequestState.ANSWERED,
            RequestState.INDETERMINATE,
        )

    def as_dict(self) -> dict:
        return {
            "sequencia": self.sequence,
            "estado": self.state.value,
            "motivo": self.reason,
            "na_fila_s": round(time.monotonic() - self.received_at, 3),
            "tocou_assinador": self.touched_backend,
            "historico": list(self.history),
        }

    def _move(self, state: RequestState) -> None:
        self.history.append(
            {
                "estado": state.value,
                "em_s": round(time.monotonic() - self.received_at, 4),
            }
        )
        self.state = state


class RequestFactory:
    """Cria tickets com numeração própria e prazo absoluto desde a fila."""

    def __init__(self, queue_timeout: float) -> None:
        self.queue_timeout = queue_timeout
        self._counter = itertools.count(1)
        self._lock = threading.Lock()
        self.pending = 0
        self.cancelled = 0
        self.indeterminate = 0

    def new(self) -> RequestTicket:
        now = time.monotonic()
        return RequestTicket(
            sequence=next(self._counter),
            received_at=now,
            queue_deadline=now + self.queue_timeout,
        )

    # -- contadores -----------------------------------------------------
    def enter(self, ticket: RequestTicket, limit: int) -> None:
        with self._lock:
            if self.pending >= limit:
                raise QueueFull(f"limite de {limit} requisições pendentes")
            self.pending += 1
        ticket.queue()

    def leave(self, ticket: RequestTicket) -> None:
        with self._lock:
            self.pending = max(0, self.pending - 1)
            if ticket.state is RequestState.CANCELLED:
                self.cancelled += 1
            if ticket.state is RequestState.INDETERMINATE:
                self.indeterminate += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "pendentes": self.pending,
                "canceladas": self.cancelled,
                "indeterminadas": self.indeterminate,
            }


def wait_for_slot(
    lock: threading.Lock,
    ticket: RequestTicket,
    stopping: threading.Event,
    conn: Optional[socket.socket] = None,
    poll: float = 0.05,
) -> Optional[CancelReason]:
    """Adquire ``lock`` verificando cancelamento a cada passo.

    Devolve ``None`` quando a trava foi adquirida **e** a requisição continua
    válida, ou o motivo do cancelamento (sem ter adquirido nada).
    """
    log = get_logger()
    while True:
        if stopping.is_set():
            ticket.cancel(CancelReason.STOPPING)
            log.info("requisição %d cancelada: %s", ticket.sequence, ticket.reason)
            return CancelReason.STOPPING
        if ticket.expired:
            ticket.cancel(CancelReason.EXPIRED)
            log.warn("requisição %d cancelada: %s", ticket.sequence, ticket.reason)
            return CancelReason.EXPIRED
        if conn is not None and peer_closed(conn):
            ticket.cancel(CancelReason.CLIENT_GONE)
            log.info("requisição %d cancelada: %s", ticket.sequence, ticket.reason)
            return CancelReason.CLIENT_GONE
        if lock.acquire(timeout=poll):
            # Reavaliação **depois** de obter a trava: entre a última checagem e
            # a aquisição pode ter chegado sinal de encerramento, o prazo pode
            # ter estourado ou o cliente pode ter sumido.
            if stopping.is_set():
                lock.release()
                ticket.cancel(CancelReason.STOPPING)
                return CancelReason.STOPPING
            if ticket.expired:
                lock.release()
                ticket.cancel(CancelReason.EXPIRED)
                return CancelReason.EXPIRED
            if conn is not None and peer_closed(conn):
                lock.release()
                ticket.cancel(CancelReason.CLIENT_GONE)
                return CancelReason.CLIENT_GONE
            return None


def pid_is_alive(pid: int) -> bool:
    """``True`` se o processo existe (sem enviar sinal)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - outro dono
        return True
    return True


__all__ = [
    "CancelReason",
    "QueueFull",
    "RequestFactory",
    "RequestState",
    "RequestTicket",
    "peer_closed",
    "pid_is_alive",
    "process_start_time",
    "wait_for_slot",
]
