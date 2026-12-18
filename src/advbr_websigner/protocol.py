"""Contrato de comandos do assinador AdvBr.

Este módulo é a única autoridade sobre três decisões que, no wrapper original,
estavam espalhadas pelo código e causaram os defeitos 1, 2, 3 e 18 apontados
na auditoria:

1. **Qual comando abre interface.** ``getVersion`` e ``getInfo`` não abrem UI e
   não tocam no token; todo o resto vai para o processo único com UI, para
   preservar ``Pkcs11Cache``/``memoryPinCache`` e a sessão ``C_Login``.
2. **Quais comandos podem ser repetidos automaticamente.** Somente os
   comprovadamente idempotentes *e* sem interface: ``getVersion`` e
   ``getInfo``. Nenhuma operação com token, assinatura, PIN ou consentimento é
   repetida sozinha — nem depois de falha de entrega. O navegador decide repetir
   explicitamente.
3. **O que é JSON aceitável.** Corpo vazio, JSON inválido, JSON que não é
   objeto ou ``command`` que não é string são recusados com erro explícito, em
   vez de virarem "comando desconhecido" e seguirem para o backend.

O texto de erro é ASCII para não depender de locale do processo que o lê.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Optional

from .errors import ProtocolError

#: Comandos que nunca abrem interface nem tocam no token.
NO_UI_COMMANDS: FrozenSet[str] = frozenset({"getVersion", "getInfo"})

#: Comandos que podem ser repetidos automaticamente sem efeito colateral.
IDEMPOTENT_COMMANDS: FrozenSet[str] = NO_UI_COMMANDS

#: Códigos de erro que este componente devolve ao navegador.
CODE_INDETERMINATE = "advbr_indeterminate"
CODE_NOT_DELIVERED = "advbr_not_delivered"
CODE_PROTOCOL = "advbr_protocol"
CODE_BACKEND_MISSING = "advbr_backend_missing"
CODE_DISPLAY = "advbr_display"
CODE_INTERNAL = "advbr_internal"
#: Daemon encerrando: nada foi entregue, repetir no navegador é seguro.
CODE_STOPPING = "advbr_stopping"
#: Fila de requisições cheia: nada foi entregue.
CODE_BUSY = "advbr_busy"

_MESSAGES = {
    CODE_INDETERMINATE: (
        "Operacao enviada ao assinador sem resposta confirmada; "
        "repita o comando no navegador."
    ),
    CODE_NOT_DELIVERED: "Nao foi possivel entregar o comando ao assinador; nada foi executado.",
    CODE_PROTOCOL: "Mensagem invalida para o assinador.",
    CODE_BACKEND_MISSING: "Assinador nao instalado para este comando.",
    CODE_DISPLAY: "Nao foi possivel abrir a interface grafica do assinador.",
    CODE_INTERNAL: "Falha interna do advbr-websigner.",
    CODE_STOPPING: "O advbr-websigner esta encerrando; repita o comando no navegador.",
    CODE_BUSY: "Muitas solicitacoes simultaneas ao assinador; repita o comando no navegador.",
}


@dataclass(frozen=True)
class Command:
    """Resultado da classificação de uma mensagem do navegador."""

    name: str
    raw: bytes
    payload: Dict[str, Any]

    @property
    def uses_ui(self) -> bool:
        return self.name not in NO_UI_COMMANDS

    @property
    def idempotent(self) -> bool:
        return self.name in IDEMPOTENT_COMMANDS


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError("campo JSON duplicado")
        result[key] = value
    return result


def decode(raw: bytes) -> Dict[str, Any]:
    """Decodifica o corpo como objeto JSON; levanta :class:`ProtocolError`."""
    if not raw:
        raise ProtocolError("corpo vazio")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ProtocolError(f"UTF-8 inválido na posição {error.start}")
    try:
        value = json.loads(text, object_pairs_hook=_unique)
    except json.JSONDecodeError as error:
        raise ProtocolError(f"JSON inválido: {error.msg} na posição {error.pos}")
    except (ValueError, RecursionError):
        raise ProtocolError("objeto inválido ou profundo demais")
    if not isinstance(value, dict):
        raise ProtocolError(f"JSON deveria ser objeto, veio {type(value).__name__}")
    return value


def classify(raw: bytes) -> Command:
    """Classifica a mensagem crua do navegador.

    ``command`` ausente ou vazio é recusado: o wrapper original tratava isso
    como comando com UI e mandava para o backend, esperando resposta que nunca
    vinha e disparando o laço de repetição.
    """
    payload = decode(raw)
    # M3: mensagem com ``command`` **e** ``advbr_ctl`` era classificada como
    # controle e podia encerrar o daemon vinda do navegador. Ambiguidade agora
    # é erro de protocolo, não escolha de precedência.
    if "command" in payload and "advbr_ctl" in payload:
        raise ProtocolError("mensagem ambígua: 'command' e 'advbr_ctl' na mesma mensagem")
    name = payload.get("command")
    if not isinstance(name, str) or not name.strip():
        raise ProtocolError("campo 'command' ausente ou não é texto")
    command = Command(name=name, raw=raw, payload=payload)
    return command


def error_frame(code: str, detail: Optional[str] = None) -> bytes:
    """Monta o corpo JSON de erro entregue ao navegador.

    A chave ``error`` é a convenção observada nas extensões; ``code`` dá um
    identificador estável para diagnóstico. A mensagem é ASCII e não contém
    caminho, PIN, certificado nem identificação do titular.
    """
    body: Dict[str, str] = {
        "error": _MESSAGES.get(code, _MESSAGES[CODE_INTERNAL]),
        "code": code if code in _MESSAGES else CODE_INTERNAL,
    }
    if detail:
        from .security import sanitize

        cleaned = sanitize(detail)
        if cleaned:
            body["detail"] = cleaned
    return json.dumps(body, ensure_ascii=True, sort_keys=True).encode("utf-8")


def is_error(body: bytes) -> bool:
    """``True`` se o corpo é um erro do próprio advbr-websigner."""
    try:
        value = json.loads(body.decode("utf-8"))
    except Exception:
        return False
    return isinstance(value, dict) and str(value.get("code", "")).startswith("advbr_")


__all__ = [
    "NO_UI_COMMANDS",
    "IDEMPOTENT_COMMANDS",
    "CODE_INDETERMINATE",
    "CODE_NOT_DELIVERED",
    "CODE_PROTOCOL",
    "CODE_BACKEND_MISSING",
    "CODE_DISPLAY",
    "CODE_INTERNAL",
    "CODE_STOPPING",
    "CODE_BUSY",
    "Command",
    "decode",
    "classify",
    "error_frame",
    "is_error",
]
