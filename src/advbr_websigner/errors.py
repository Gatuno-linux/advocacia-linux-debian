"""Exceções do advbr-websigner.

Todas carregam ``code`` estável (usado em diagnóstico e em testes) e uma
mensagem curta em português brasileiro, sem dado sensível.
"""

from __future__ import annotations


class AdvBrError(Exception):
    """Base de todas as falhas do advbr-websigner."""

    code = "advbr_error"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or self.__doc__ or self.code)
        self.message = message or (self.__doc__ or self.code).strip()

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message


class FramingError(AdvBrError):
    """Falha no enquadramento Native Messaging."""

    code = "framing_error"


class TruncatedHeader(FramingError):
    """Cabeçalho de 4 bytes incompleto."""

    code = "truncated_header"


class TruncatedBody(FramingError):
    """Corpo da mensagem menor que o tamanho anunciado."""

    code = "truncated_body"


class OversizedMessage(FramingError):
    """Mensagem maior que o limite configurado."""

    code = "oversized_message"


class EmptyMessage(FramingError):
    """Mensagem com corpo de zero bytes."""

    code = "empty_message"


class ProtocolError(AdvBrError):
    """JSON ausente, inválido ou de tipo inesperado."""

    code = "protocol_error"


class SecurityError(AdvBrError):
    """Caminho, permissão ou par inaceitável (recusa por segurança)."""

    code = "security_error"


class DisplayUnavailable(AdvBrError):
    """Não há display X livre na faixa reservada, ou o Xwayland não subiu."""

    code = "display_unavailable"


class BackendNotConfigured(AdvBrError):
    """O componente assinador solicitado não está instalado."""

    code = "backend_not_configured"


class BackendUnavailable(AdvBrError):
    """O componente existe, mas não pôde ser executado."""

    code = "backend_unavailable"


class BackendIndeterminate(AdvBrError):
    """A requisição foi entregue e o resultado é desconhecido.

    Nunca é reenviada automaticamente: repetir uma operação não idempotente
    depois de entrega incerta pode assinar duas vezes.
    """

    code = "advbr_indeterminate"


class DaemonUnavailable(AdvBrError):
    """O daemon não respondeu dentro do prazo (não foi possível conectar)."""

    code = "daemon_unavailable"


__all__ = [
    "AdvBrError",
    "FramingError",
    "TruncatedHeader",
    "TruncatedBody",
    "OversizedMessage",
    "EmptyMessage",
    "ProtocolError",
    "SecurityError",
    "DisplayUnavailable",
    "BackendNotConfigured",
    "BackendUnavailable",
    "BackendIndeterminate",
    "DaemonUnavailable",
]
