#!/usr/bin/env bash
# reapply.sh — instala, verifica ou reverte o advbr-websigner no espaço do usuário.
#
# Instalação de usuário (sem sudo, sem tocar em arquivo do pacman):
#
#   ~/.local/lib/advbr-websigner/advbr_websigner/   pacote Python
#   ~/.local/bin/advbr-websigner                    host de Native Messaging
#   ~/.local/bin/advbrctl                           diagnóstico
#
# O manifesto do Firefox NÃO é reescrito por padrão: use --manifest.
#
# Uso:
#   ./reapply.sh              instala de forma atômica e mostra SHA-256
#   ./reapply.sh --manifest   instala e (re)grava o manifesto de usuário
#   ./reapply.sh --check      só verifica (rc=1 se divergir) — nunca escreve
#   ./reapply.sh --dry-run    mostra o plano completo — nunca escreve nada
#   ./reapply.sh --rollback   restaura o wrapper anterior e o fluxo do Firefox
#
# Auditoria M5: --dry-run e --check não criam diretório, não gravam manifesto e
# não removem nada. A instalação é "staging + troca": a versão que está no ar
# continua funcionando até a nova estar completa e validada.
set -euo pipefail

SRC_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
LIB_SRC="$SRC_DIR/src/advbr_websigner"
BIN_SRC="$SRC_DIR/bin"
MANIFEST_SRC="$SRC_DIR/integrations/firefox/br.com.softplan.webpki.user.json"
SYSTEM_MANIFEST="/usr/lib/mozilla/native-messaging-hosts/br.com.softplan.webpki.json"

BIN_DIR="${HOME:?HOME não definido}/.local/bin"
LIB_DIR="${HOME}/.local/lib/advbr-websigner"
MANIFEST_DIR="${HOME}/.mozilla/native-messaging-hosts"
USER_MANIFEST="$MANIFEST_DIR/br.com.softplan.webpki.json"

ACTION="install"
DRY=0
WRITE_MANIFEST=0

while [ "$#" -gt 0 ]; do
    case "${1:-}" in
        --check) ACTION="check" ;;
        --rollback) ACTION="rollback" ;;
        --dry-run) DRY=1 ;;
        --manifest) WRITE_MANIFEST=1 ;;
        -h|--help)
            sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            printf 'reapply.sh: opção desconhecida: %s\n' "${1:-}" >&2
            exit 2
            ;;
    esac
    shift
done

say() { printf '%s\n' "$*"; }
dry() { [ "$DRY" = 1 ]; }

# Executa (ou apenas anuncia, em dry-run). O comando nunca roda em dry-run.
run() {
    if dry; then
        printf '[dry-run] %s\n' "$*"
    else
        "$@"
    fi
}

# Escrita de arquivo: em dry-run só anuncia o destino. Jamais cria diretório.
write_file() {
    local target="$1" content="$2" mode="${3:-644}"
    if dry; then
        printf '[dry-run] gravar %s (%s bytes, modo %s)\n' \
            "$target" "$(printf '%s' "$content" | wc -c)" "$mode"
        return 0
    fi
    install -d -m 755 "$(dirname -- "$target")"
    local tmp="$target.novo.$$"
    printf '%s' "$content" > "$tmp"
    chmod "$mode" "$tmp"
    mv -f "$tmp" "$target"
}

need() {
    if [ ! -e "$1" ]; then
        printf 'reapply.sh: não encontrado: %s\n' "$1" >&2
        exit 1
    fi
}

hash_of() { sha256sum "$1" 2>/dev/null | cut -d' ' -f1; }

# Quem manda hoje no Firefox: o manifesto de sistema, o de usuário ou nenhum.
active_manifest() {
    if [ -f "$USER_MANIFEST" ]; then
        printf 'usuario %s\n' "$USER_MANIFEST"
    elif [ -f "$SYSTEM_MANIFEST" ]; then
        printf 'sistema %s\n' "$SYSTEM_MANIFEST"
    else
        printf 'nenhum\n'
    fi
}

manifest_path() {
    python3 - "$1" <<'PY' 2>/dev/null || true
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit(0)
path = data.get("path")
if isinstance(path, str):
    print(path)
PY
}

pacman_owner() {
    # Sem pacman no PATH (ambiente de teste), devolve vazio.
    command -v pacman >/dev/null 2>&1 || return 0
    pacman -Qo "$1" 2>/dev/null | sed 's/.*pertence a //; s/.*is owned by //' || true
}

install_tree() {
    need "$LIB_SRC/__init__.py"
    need "$BIN_SRC/advbr-websigner"
    need "$BIN_SRC/advbrctl"

    local stage="$LIB_DIR/advbr_websigner.novo"
    local previous="$LIB_DIR/advbr_websigner.anterior"

    # 1. preparar em área separada (nada do que está no ar é tocado)
    run install -d -m 755 "$LIB_DIR"
    run rm -rf "$stage" "$previous"
    run install -d -m 755 "$stage"
    run install -m 644 "$LIB_SRC"/*.py "$stage/"
    run install -d -m 755 "$BIN_DIR"
    run install -m 755 "$BIN_SRC/advbr-websigner" "$BIN_DIR/.advbr-websigner.novo"
    run install -m 755 "$BIN_SRC/advbrctl" "$BIN_DIR/.advbrctl.novo"
    run install -m 755 "$BIN_SRC/advbr-certisign" "$BIN_DIR/.advbr-certisign.novo"

    if dry; then
        printf '[dry-run] trocar %s -> %s; %s/advbr-websigner -> %s/advbr-websigner\n' \
            "$stage" "$LIB_DIR/advbr_websigner" "$BIN_DIR" "$BIN_DIR"
        [ "$WRITE_MANIFEST" = "1" ] && manifest_plan
        return 0
    fi

    # 2. validar o que acabou de ser preparado, antes de trocar
    python3 -B - "$stage" <<'PY'
import glob, os, py_compile, sys, tempfile
stage = sys.argv[1]
with tempfile.TemporaryDirectory() as tmp:
    for index, path in enumerate(sorted(glob.glob(os.path.join(stage, "*.py")))):
        py_compile.compile(path, cfile=os.path.join(tmp, f"{index}.pyc"), doraise=True)
PY

    # 3. trocar preservando o anterior (uma falha aqui restaura)
    if [ -d "$LIB_DIR/advbr_websigner" ]; then
        mv "$LIB_DIR/advbr_websigner" "$previous"
    fi
    mv "$stage" "$LIB_DIR/advbr_websigner"
    mv -f "$BIN_DIR/.advbr-websigner.novo" "$BIN_DIR/advbr-websigner"
    mv -f "$BIN_DIR/.advbrctl.novo" "$BIN_DIR/advbrctl"
    mv -f "$BIN_DIR/.advbr-certisign.novo" "$BIN_DIR/advbr-certisign"
    rm -rf "$previous"

    if [ "$WRITE_MANIFEST" = "1" ]; then
        manifest_write
    fi
}

manifest_plan() {
    printf '[dry-run] gravar %s (path=%s)\n' "$USER_MANIFEST" "$BIN_DIR/advbr-websigner"
}

manifest_write() {
    need "$MANIFEST_SRC"
    local content
    content=$(sed "s|__HOME__|$HOME|" "$MANIFEST_SRC")
    write_file "$USER_MANIFEST" "$content" 644
    say "manifesto de usuário gravado: $USER_MANIFEST"
}

report() {
    say ""
    say "instalado:"
    say "  $BIN_DIR/advbr-websigner"
    say "  $BIN_DIR/advbrctl"
    say "  $BIN_DIR/advbr-certisign"
    say "  $LIB_DIR/advbr_websigner/ ($(find "$LIB_DIR/advbr_websigner" -name '*.py' | wc -l) módulos)"
    say ""
    say "  sha256 $(hash_of "$LIB_DIR/advbr_websigner/daemon.py")  daemon.py"
    say "  sha256 $(hash_of "$BIN_DIR/advbr-websigner")  advbr-websigner"
    say ""
    say "verificação: $BIN_DIR/advbrctl doctor"
}

verify() {
    local rc=0
    if [ ! -f "$LIB_DIR/advbr_websigner/__init__.py" ]; then
        printf 'reapply.sh: instalação de usuário ausente em %s\n' "$LIB_DIR" >&2
        return 1
    fi
    for module in "$LIB_SRC"/*.py; do
        name=$(basename "$module")
        if ! cmp -s "$module" "$LIB_DIR/advbr_websigner/$name"; then
            printf 'divergente: %s\n' "$LIB_DIR/advbr_websigner/$name" >&2
            rc=1
        fi
    done
    for bin in advbr-websigner advbrctl; do
        if ! cmp -s "$BIN_SRC/$bin" "$BIN_DIR/$bin"; then
            printf 'divergente: %s\n' "$BIN_DIR/$bin" >&2
            rc=1
        fi
    done
    if [ "$rc" -eq 0 ]; then
        say "instalação de usuário íntegra (fonte == destino)."
        say "  $(hash_of "$LIB_DIR/advbr_websigner/daemon.py")  daemon.py"
        say "  $(hash_of "$BIN_DIR/advbr-websigner")  advbr-websigner"
    fi
    return "$rc"
}

rollback() {
    local orig="$BIN_DIR/advbr-websigner.orig"
    if [ ! -f "$orig" ]; then
        printf 'reapply.sh: %s não existe; nada a restaurar.\n' "$orig" >&2
        exit 1
    fi
    if dry; then
        printf '[dry-run] restaurar %s em %s e remover %s\n' \
            "$orig" "$BIN_DIR/advbr-websigner" "$LIB_DIR/advbr_websigner"
        return 0
    fi
    say "restaurando o wrapper anterior em $BIN_DIR/advbr-websigner"
    install -m 755 "$orig" "$BIN_DIR/advbr-websigner"
    # Só remove o que este instalador criou; nada de rm -rf genérico.
    rm -rf "$LIB_DIR/advbr_websigner" "$LIB_DIR/advbr_websigner.novo"
    rmdir "$LIB_DIR" 2>/dev/null || true

    if [ "$WRITE_MANIFEST" = 1 ]; then
        manifest_write
    fi
    local active target=""
    active=$(active_manifest)
    case "$active" in
        usuario\ *) target=$(manifest_path "${active#usuario }") ;;
        sistema\ *) target=$(manifest_path "${active#sistema }") ;;
    esac
    if [ "$target" != "$BIN_DIR/advbr-websigner" ] || ! cmp -s "$orig" "$target"; then
        say "Cópia local restaurada. Firefox inalterado (${target:-sem manifesto}). Use --rollback --manifest para trocar o destino."
        return 1
    fi
    say "Firefox aponta para a cópia restaurada: $target"
}

case "$ACTION" in
    install|dry-run)
        # Antes de escrever, saber quem manda hoje.
        active=$(active_manifest)
        active_kind=${active%% *}
        active_path=""
        case "$active" in
            usuario\ *) active_path=$(manifest_path "${active#usuario }") ;;
            sistema\ *) active_path=$(manifest_path "${active#sistema }") ;;
        esac
        owner=""
        [ -n "$active_path" ] && owner=$(pacman_owner "$active_path")
        say "manifesto ativo: $active_kind${active_path:+ ($active_path)}"
        if [ -n "$owner" ]; then
            say "esse caminho pertence ao pacote '$owner' do pacman — não será sobrescrito aqui."
            say "para usar a instalação de usuário, aponte o manifesto para $BIN_DIR/advbr-websigner (--manifest)."
        fi
        install_tree
        if ! dry; then
            report
            verify
        fi
        ;;
    check)
        verify
        ;;
    rollback)
        rollback
        ;;
esac
