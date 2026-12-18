"""Canal com o processo do assinador: entrega, espera e classificação.

Aqui mora a correção mais importante da auditoria (itens 1, 2, 3, 7, 14):
**distinguir falha antes do envio de falha depois do envio** e nunca repetir
sozinho uma operação que pode assinar.

Estados de entrega observáveis:

``NOT_SENT``
    Nada foi escrito, ou a escrita falhou no primeiro byte. O assinador não viu
    nada: repetir é seguro quando o comando é idempotente, e devolver erro
    definitivo também (nada foi executado).

``SENT``
    O quadro completo foi escrito. A partir daqui o resultado é **desconhecido**
    se não houver resposta: pode ter assinado. Nunca é reenviado
    automaticamente; o canal é considerado contaminado e o processo é encerrado.

``PARTIAL``
    A escrita foi interrompida no meio do quadro. O backend, em geral, descarta
    o quadro incompleto, mas isso não é garantido: tratado como ``SENT`` para
    efeito de não-repetição.

A leitura usa ``select`` no descritor e prazo por operação. A espera por
interação humana (janela de PIN/consentimento mapeada) é distinguida de
travamento pelo chamador, que informa ``extend`` — uma função que devolve
segundos adicionais enquanto houver diálogo na tela e nada enquanto não houver.
"""

from __future__ import annotations

import os
import select
import struct
import subprocess
import time
from enum import Enum
from typing import Callable, Optional

from .diag import get_logger
from .display import terminate_process
from .errors import BackendIndeterminate, BackendUnavailable, FramingError
from .framing import HEADER_SIZE, max_outbound

_HEADER = struct.Struct("<I")

#: Prazo padrão para entregar um quadro ao assinador (segundos). Um componente
#: que não lê não pode segurar a trava global: a escrita expira e o chamador
#: decide (nada entregue -> erro definitivo; parcial -> indeterminado).
DEFAULT_WRITE_TIMEOUT = 5.0


class DeliveryState(str, Enum):
    """Quanto da requisição chegou ao assinador."""

    NOT_SENT = "not_sent"
    PARTIAL = "partial"
    SENT = "sent"


class ResponseTimeout(Exception):
    """Nenhuma resposta dentro do prazo — resultado indeterminado."""


def write_timeout() -> float:
    """Prazo padrão de escrita, respeitando ``ADVBR_WRITE_TIMEOUT``."""
    from .paths import float_from_env

    value = float_from_env("ADVBR_WRITE_TIMEOUT", DEFAULT_WRITE_TIMEOUT)
    return value if value > 0 else DEFAULT_WRITE_TIMEOUT


def write_frame_fd(
    fd: int,
    payload: bytes,
    timeout: Optional[float] = None,
    deadline: Optional[float] = None,
    permitted=None,
) -> DeliveryState:
    """Escreve um quadro em ``fd`` sem poder bloquear para sempre.

    O defeito da auditoria A2: ``os.write`` num pipe sem leitor ficava pendente
    indefinidamente e, como a trava global só era liberada depois, o daemon
    inteiro parava. Aqui o descritor entra em modo não bloqueante e a espera é
    feita com ``select`` dentro de um prazo monotônico. No fim o modo original
    é restaurado: quem chamou pode continuar usando o descritor como antes.

    ``NOT_SENT`` só quando **nenhum** byte saiu; a partir do primeiro byte a
    resposta é ``PARTIAL`` (não se repete operação sensível) ou ``SENT``.
    """
    data = _HEADER.pack(len(payload)) + payload
    limit = deadline if deadline is not None else time.monotonic() + (
        timeout if timeout is not None else write_timeout()
    )
    written = 0
    try:
        previous_blocking = os.get_blocking(fd)
    except OSError:  # pragma: no cover - fd especial
        previous_blocking = True
    try:
        os.set_blocking(fd, False)
    except OSError:  # pragma: no cover
        return DeliveryState.NOT_SENT
    try:
        while written < len(data):
            remaining = limit - time.monotonic()
            if remaining <= 0:
                break
            try:
                _, ready, _ = select.select([], [fd], [], min(remaining, 0.25))
            except (OSError, ValueError) as error:
                get_logger().debug("select de escrita falhou: %s", error)
                break
            if not ready:
                continue
            try:
                if not written and permitted is not None and not permitted():
                    return DeliveryState.NOT_SENT
                sent = os.write(fd, memoryview(data)[written:])
            except (BlockingIOError, InterruptedError):
                continue
            except (BrokenPipeError, ConnectionResetError, OSError) as error:
                get_logger().debug("escrita interrompida após %d bytes: %s", written, error)
                break
            if sent <= 0:  # pragma: no cover - write devolvendo 0
                break
            written += sent
    finally:
        try:
            os.set_blocking(fd, previous_blocking)
        except OSError:  # pragma: no cover
            pass
    if written >= len(data):
        return DeliveryState.SENT
    if written == 0:
        get_logger().debug("envio não iniciado (nada escrito)")
        return DeliveryState.NOT_SENT
    get_logger().warn("envio interrompido após %d de %d bytes", written, len(data))
    return DeliveryState.PARTIAL


def read_frame_fd(
    fd: int,
    timeout: float,
    extend: Optional[Callable[[], Optional[float]]] = None,
    addrinfo: str = "",
) -> bytes:
    """Lê um quadro de ``fd`` com prazo, tolerando leitura parcial.

    ``extend`` é consultada apenas quando o prazo principal se esgota; se ela
    devolver segundos positivos, o prazo é renovado (é assim que a espera pelo
    PIN não vira "travamento"). Levanta :class:`ResponseTimeout` quando o prazo
    termina sem resposta completa.
    """
    limit = max_outbound()
    deadline = time.monotonic() + timeout
    buffer = bytearray()
    need = HEADER_SIZE
    body_size: Optional[int] = None

    while True:
        while len(buffer) < need:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                extra = extend() if extend is not None else None
                if extra and extra > 0:
                    deadline = time.monotonic() + extra
                    continue
                raise ResponseTimeout(
                    f"sem resposta completa em {timeout:.0f}s{(': ' + addrinfo) if addrinfo else ''}"
                )
            try:
                ready, _, _ = select.select([fd], [], [], min(remaining, 0.5))
            except (OSError, ValueError) as error:  # pragma: no cover - fd inválido
                raise ResponseTimeout(f"descritor inválido: {error}")
            if not ready:
                continue
            try:
                chunk = os.read(fd, need - len(buffer))
            except (BlockingIOError, InterruptedError):  # pragma: no cover
                continue
            except OSError as error:
                raise ResponseTimeout(f"leitura falhou: {error.strerror}")
            if not chunk:
                raise ResponseTimeout(
                    "o assinador encerrou a saída antes de responder"
                )
            buffer.extend(chunk)

        if body_size is None:
            (body_size,) = _HEADER.unpack(bytes(buffer[:HEADER_SIZE]))
            if body_size > limit:
                raise FramingError(
                    f"resposta de {body_size} bytes excede o limite de {limit} bytes"
                )
            need = HEADER_SIZE + body_size
            if body_size == 0:
                raise FramingError("resposta com corpo de zero bytes")
        if len(buffer) >= need:
            return bytes(buffer[HEADER_SIZE:need])


class SignerProcess:
    """Um processo de assinador de vida longa, com entrega e leitura seguras."""

    def __init__(self, backend, extra_args=(), display_env=None) -> None:
        self.backend = backend
        self._extra_args = tuple(extra_args)
        self._display_env = dict(display_env) if display_env else {}
        self.proc: Optional[subprocess.Popen] = None
        self.delivery: DeliveryState = DeliveryState.NOT_SENT
        self._log = get_logger()

    # -- ciclo ----------------------------------------------------------
    def ensure(self) -> subprocess.Popen:
        if self.proc is not None and self.proc.poll() is None:
            return self.proc
        self.close()
        self.proc = self.backend.spawn(self._extra_args, self._display_env or None)
        self.delivery = DeliveryState.NOT_SENT
        return self.proc

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def exit_code(self) -> Optional[int]:
        return None if self.proc is None else self.proc.poll()

    def close(self, grace: float = 2.0) -> None:
        proc, self.proc = self.proc, None
        terminate_process(proc, grace=grace)

    # -- protocolo ------------------------------------------------------
    def send(self, payload: bytes, permitted=None) -> DeliveryState:
        """Entrega o quadro e registra o estado da entrega."""
        proc = self.ensure()
        if proc.stdin is None:  # pragma: no cover - Popen sempre cria o pipe
            raise BackendUnavailable("stdin do assinador indisponível")
        state = write_frame_fd(proc.stdin.fileno(), payload, permitted=permitted)
        self.delivery = state
        return state

    def receive(
        self,
        timeout: float,
        extend: Optional[Callable[[], Optional[float]]] = None,
    ) -> bytes:
        """Espera a resposta.

        Levanta :class:`ResponseTimeout` no prazo e
        :class:`~advbr_websigner.errors.BackendUnavailable` se o processo já
        morreu sem responder.
        """
        proc = self.proc
        if proc is None or proc.stdout is None:
            raise BackendUnavailable("assinador não está em execução")
        # Não se conclui "morreu sem responder" pelo poll(): ele não diz nada
        # sobre bytes já gravados no pipe. Só depois de drenar tudo é que o EOF
        # aparece — e é o `read_frame_fd` que vê o EOF.
        try:
            return read_frame_fd(proc.stdout.fileno(), timeout, extend=extend)
        except ResponseTimeout as error:
            code = proc.poll()
            if code is not None:
                raise BackendIndeterminate(
                    f"assinador encerrou sem responder (código {code})"
                ) from error
            raise

    def request(self, payload: bytes, timeout: float, extend=None) -> bytes:
        """Conveniência para um ciclo completo, sem repetir nada."""
        self.send(payload)
        return self.receive(timeout, extend=extend)

    def describe(self) -> str:
        state = "rodando" if self.alive() else "parado"
        return f"{self.backend.name} ({state}, entrega={self.delivery.value})"


__all__ = [
    "DEFAULT_WRITE_TIMEOUT",
    "DeliveryState",
    "ResponseTimeout",
    "write_frame_fd",
    "write_timeout",
    "read_frame_fd",
    "SignerProcess",
]
