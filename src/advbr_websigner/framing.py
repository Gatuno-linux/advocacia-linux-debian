"""Enquadramento Native Messaging: 4 bytes little-endian + corpo JSON.

Regras que este módulo garante (e que os testes cobrem):

* tamanho é lido em 4 bytes, nunca "o que vier";
* o corpo é lido até o tamanho anunciado, tolerando leituras parciais;
* mensagem truncada é distinguida de fim de arquivo limpo;
* mensagem vazia é distinguida de fim de arquivo limpo;
* existe limite explícito nos dois sentidos.

Limites, e por que estes números:

* **navegador -> host**: a documentação da Mozilla permite até 4 GB nessa
  direção, mas um limite real evita que um cliente defeituoso faça o daemon
  alocar memória sem teto. O padrão é 64 MiB, configurável por
  ``ADVBR_MAX_INBOUND`` para quem assinar documentos maiores.
* **host -> navegador**: a Mozilla documenta 1 MB como teto de mensagem do
  aplicativo para a extensão. Mensagens maiores são recusadas aqui, com
  diagnóstico, em vez de "sumirem" dentro do navegador.
  https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/Native_messaging

Nenhuma dessas rotinas escreve em stdout por conta própria.
"""

from __future__ import annotations

import io
import struct
from typing import Any, BinaryIO, Optional

from .errors import EmptyMessage, OversizedMessage, TruncatedBody, TruncatedHeader

#: Teto de mensagem navegador -> aplicativo (bytes).
DEFAULT_MAX_INBOUND = 64 * 1024 * 1024

#: Teto de mensagem aplicativo -> navegador (bytes), conforme a documentação
#: da Mozilla para Native Messaging.
DEFAULT_MAX_OUTBOUND = 1024 * 1024

_HEADER = struct.Struct("<I")
HEADER_SIZE = _HEADER.size


def max_inbound() -> int:
    """Teto efetivo de entrada, respeitando ``ADVBR_MAX_INBOUND``."""
    from .paths import int_from_env

    value = int_from_env("ADVBR_MAX_INBOUND", DEFAULT_MAX_INBOUND)
    return value if value >= HEADER_SIZE else DEFAULT_MAX_INBOUND


def max_outbound() -> int:
    """Teto efetivo de saída, respeitando ``ADVBR_MAX_OUTBOUND``."""
    from .paths import int_from_env

    value = int_from_env("ADVBR_MAX_OUTBOUND", DEFAULT_MAX_OUTBOUND)
    return min(value, DEFAULT_MAX_OUTBOUND) if value > 0 else DEFAULT_MAX_OUTBOUND


def read_exact(stream: BinaryIO, size: int) -> Optional[bytes]:
    """Lê exatamente ``size`` bytes.

    Devolve ``None`` em fim de arquivo limpo (nada lido). Se parte dos bytes
    chegou, levanta :class:`TruncatedHeader`/``TruncatedBody`` pelo chamador.
    """
    if size == 0:
        return b""
    chunks = bytearray()
    while len(chunks) < size:
        chunk = stream.read(size - len(chunks))
        if not chunk:
            break
        chunks.extend(chunk)
    if not chunks:
        return None
    if len(chunks) < size:
        raise _partial(size, len(chunks))
    return bytes(chunks)


def _partial(expected: int, got: int) -> Exception:
    if expected == HEADER_SIZE:
        return TruncatedHeader(
            f"cabeçalho incompleto: {got} de {expected} bytes"
        )
    return TruncatedBody(f"corpo incompleto: {got} de {expected} bytes")


def read_frame(stream: BinaryIO, limit: Optional[int] = None) -> Optional[bytes]:
    """Lê uma mensagem enquadrada de um fluxo.

    Retorna ``None`` em fim de arquivo limpo (nenhum byte lido). Levanta
    :class:`TruncatedHeader`, :class:`TruncatedBody`, :class:`EmptyMessage` ou
    :class:`OversizedMessage` nos casos correspondentes.
    """
    limit = max_inbound() if limit is None else limit
    header = read_exact(stream, HEADER_SIZE)
    if header is None:
        return None
    if len(header) < HEADER_SIZE:  # pragma: no cover - read_exact já valida
        raise TruncatedHeader(f"cabeçalho incompleto: {len(header)} de {HEADER_SIZE}")
    (size,) = _HEADER.unpack(header)
    if size > limit:
        raise OversizedMessage(
            f"mensagem de {size} bytes excede o limite de {limit} bytes"
        )
    if size == 0:
        raise EmptyMessage("mensagem com corpo de zero bytes")
    body = read_exact(stream, size)
    if body is None:
        raise TruncatedBody(f"corpo ausente: 0 de {size} bytes")
    if len(body) < size:
        raise TruncatedBody(f"corpo incompleto: {len(body)} de {size} bytes")
    return body


def encode_frame(payload: bytes) -> bytes:
    """Monta uma mensagem enquadrada (cabeçalho + corpo)."""
    return _HEADER.pack(len(payload)) + payload


def write_frame(stream: BinaryIO, payload: bytes) -> None:
    """Escreve uma mensagem enquadrada e descarrega o buffer.

    Recusa, com :class:`OversizedMessage`, mensagens acima do teto
    aplicativo -> navegador: o navegador as descartaria de qualquer forma.
    """
    limit = max_outbound()
    if len(payload) > limit:
        raise OversizedMessage(
            f"resposta de {len(payload)} bytes excede o limite de {limit} bytes"
        )
    stream.write(encode_frame(payload))
    stream.flush()


def recv_exact(sock: Any, size: int) -> Optional[bytes]:
    """Lê exatamente ``size`` bytes de um socket.

    ``None`` em EOF limpo; ``TruncatedHeader``/``TruncatedBody`` se o par
    fechar no meio.
    """
    if size == 0:
        return b""
    chunks = bytearray()
    while len(chunks) < size:
        chunk = sock.recv(size - len(chunks))
        if not chunk:
            break
        chunks.extend(chunk)
    if not chunks:
        return None
    if len(chunks) < size:
        raise _partial(size, len(chunks))
    return bytes(chunks)


def recv_frame(sock: Any, limit: Optional[int] = None) -> Optional[bytes]:
    """Lê uma mensagem enquadrada de um socket conectado.

    ``None`` significa que o par fechou a conexão de forma limpa.
    """
    limit = max_inbound() if limit is None else limit
    header = recv_exact(sock, HEADER_SIZE)
    if header is None:
        return None
    (size,) = _HEADER.unpack(header)
    if size > limit:
        raise OversizedMessage(
            f"mensagem de {size} bytes excede o limite de {limit} bytes"
        )
    if size == 0:
        raise EmptyMessage("mensagem com corpo de zero bytes")
    body = recv_exact(sock, size)
    if body is None:
        raise TruncatedBody(f"corpo ausente: 0 de {size} bytes")
    return body


def send_frame(sock: Any, payload: bytes) -> None:
    """Envia uma mensagem enquadrada por um socket conectado."""
    sock.sendall(encode_frame(payload))


def buffered(stream: BinaryIO) -> BinaryIO:
    """Garante leitura em blocos (``read`` pode devolver menos que o pedido)."""
    if isinstance(stream, io.RawIOBase):  # pragma: no cover - sys.stdin já é Buffered
        return io.BufferedReader(stream)  # type: ignore[return-value]
    return stream


__all__ = [
    "DEFAULT_MAX_INBOUND",
    "DEFAULT_MAX_OUTBOUND",
    "HEADER_SIZE",
    "max_inbound",
    "max_outbound",
    "read_exact",
    "read_frame",
    "encode_frame",
    "write_frame",
    "recv_exact",
    "recv_frame",
    "send_frame",
    "buffered",
]
