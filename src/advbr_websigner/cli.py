"""Pontos de entrada de linha de comando.

Dois binários, um módulo:

``advbr-websigner``
    Host de Native Messaging. Sem argumentos, conversa com o Firefox por
    stdin/stdout. Com ``--daemon``, roda o servidor de sessão.

``advbrctl``
    Diagnóstico. Nunca abre interface, nunca pede PIN, nunca altera nada.

Os dois compartilham este ``main`` e a mesma configuração de ambiente, o que
mantém comportamento idêntico entre instalação de usuário (``~/.local``) e
instalação por pacote (``/usr``).
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional

from . import PROGRAM_NAME, __version__

USAGE = f"""\
{PROGRAM_NAME} {__version__}

Uso:
  advbr-websigner                 host de Native Messaging (padrão, para o Firefox)
  advbr-websigner --daemon        sobe o daemon de sessão
  advbr-websigner --version       mostra a versão
  advbr-websigner --help          mostra esta ajuda
  advbrctl <comando>              diagnóstico (ver `advbrctl --help`)

Opções do daemon:
  --backend=auto|native           caminho de execução do assinador
  --componentes=<dir>             diretório dos componentes instalados
  --backend-cmd=<cmd>             comando do assinador (teste e diagnóstico)
  --compositor=umbriel|none       controle de janela do Xwayland dedicado
  --component=websigner|certisign qual assinador esta sessão serve

Ambiente (todas opcionais): ADVBR_IDLE_TIMEOUT, ADVBR_NO_FIREFOX_GRACE,
ADVBR_MAX_INBOUND, ADVBR_MAX_OUTBOUND, ADVBR_DISPLAY_RANGE, ADVBR_LOG_LEVEL,
ADVBR_LOG_FILE, ADVBR_BACKEND, ADVBR_COMPONENTS_DIR, ADVBR_SUPPRESS_UI.
Documentação completa em docs/configuration.md.
"""


def parse_daemon_options(args: List[str]) -> tuple:
    """Separa opções conhecidas do daemon dos argumentos repassados."""
    backend: Optional[str] = None
    components: Optional[str] = None
    backend_cmd: Optional[List[str]] = None
    compositor: Optional[str] = None
    component: str = "websigner"
    rest: List[str] = []

    index = 0
    while index < len(args):
        arg = args[index]
        if arg.startswith("--backend="):
            backend = arg.split("=", 1)[1].strip() or None
        elif arg.startswith("--componentes="):
            components = arg.split("=", 1)[1].strip() or None
        elif arg.startswith("--componentes-dir="):
            components = arg.split("=", 1)[1].strip() or None
        elif arg.startswith("--backend-cmd="):
            raw = arg.split("=", 1)[1].strip()
            backend_cmd = raw.split(" ") if raw else None
        elif arg.startswith("--compositor="):
            compositor = arg.split("=", 1)[1].strip() or None
        elif arg.startswith("--component=") or arg.startswith("--componente="):
            component = arg.split("=", 1)[1].strip() or "websigner"
        elif arg.startswith("--signer-arg="):
            # Argumento destinado ao componente, opt-in e explícito. Antes, o
            # que o Firefox mandava era descartado em silêncio (cli) embora o
            # cliente dissesse que repassava — inconsistência da auditoria M5.
            rest.append(arg.split("=", 1)[1])
        elif arg.startswith("--"):
            raise SystemExit(f"opção desconhecida do daemon: {arg}")
        else:
            rest.append(arg)
        index += 1
    return backend, components, backend_cmd, compositor, component, rest


def main(argv: Optional[List[str]] = None) -> int:
    """Entrada de ``advbr-websigner``."""
    args = list(sys.argv[1:] if argv is None else argv)

    if args and args[0] in ("--help", "-h"):
        sys.stdout.write(USAGE)
        return 0
    if args and args[0] in ("--version", "-V"):
        sys.stdout.write(f"{PROGRAM_NAME} {__version__}\n")
        return 0

    if args and args[0] == "--daemon":
        from .daemon import run_daemon

        backend, components, backend_cmd, compositor, component, rest = parse_daemon_options(
            args[1:]
        )
        return run_daemon(
            extra_args=rest,
            backend_kind=backend,
            components=components,
            backend_cmd=backend_cmd,
            compositor=compositor,
            component=component,
        )

    from .client import main as client_main

    return client_main(args)


def filter_browser_arguments(args: List[str]) -> List[str]:
    """Valida o que o Firefox passa ao host (M5).

    O contrato do Native Messaging manda **dois** argumentos posicionais: o
    caminho do manifesto e o id da extensão. Eles não são opções do programa e
    não devem escolher backend nem argumento do assinador. Qualquer opção
    desconhecida é recusada com erro em stderr — nunca ignorada em silêncio.
    """
    kept = []
    positional = 0
    component = False
    for arg in args:
        if not arg.startswith("-"):
            positional += 1
            continue
        if positional:
            raise SystemExit("opção após argumento do Firefox")
        if arg in ("--component=websigner", "--component=certisign") and not component:
            component = True
        elif arg.startswith("--backend-cmd=") and os.environ.get("ADVBR_TEST_MODE") == "1":
            pass
        elif arg not in ("--no-spawn", "--backend=native"):
            raise SystemExit("opção não permitida no cliente")
        kept.append(arg)
    if positional > 2 or (positional and any(not x.startswith("--component=") for x in kept)):
        raise SystemExit("argumentos incompatíveis com o Firefox")
    return kept


__all__ = ["filter_browser_arguments", "main", "parse_daemon_options", "USAGE"]
