#!/usr/bin/env bash
# run-tests.sh — suíte completa em um comando.
#
# Não toca no daemon de produção, no token nem em $HOME:
# cada teste usa XDG_RUNTIME_DIR/XDG_STATE_HOME temporários e um assinador
# sintético. Testes que dependem de Xwayland/Wayland são pulados (e contados
# como "não verificados") quando o ambiente não oferece.
#
#   ./scripts/run-tests.sh            suíte inteira
#   ./scripts/run-tests.sh -v         com nome de cada teste
#   ./scripts/run-tests.sh -k daemon  só o que casa com o padrão
set -euo pipefail

SRC_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$SRC_DIR/tests"

export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-${TMPDIR:-/tmp}/advbr-websigner-pyc}"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$SRC_DIR/src"
# Ambiente que embarca o próprio Python exporta LD_LIBRARY_PATH;
# herdada pelos subprocessos, ela troca as bibliotecas do interpretador e a suíte
# falha sem defeito no produto. O resultado não pode depender de quem invoca.
unset LD_LIBRARY_PATH LD_PRELOAD

exec python3 -B -W error::ResourceWarning -m unittest discover -s . "$@"
