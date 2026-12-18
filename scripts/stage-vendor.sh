#!/usr/bin/env bash
# stage-vendor.sh — prepara o payload local dos componentes proprietários.
#
# Os binários do SafeSign, do Softplan Web Signer e do Certisign **não são
# redistribuídos** por este projeto. Os pacotes Debian de componente consomem
# uma cópia local, feita aqui, a partir de uma origem privada fornecida pelo
# usuário. O resultado vai para `vendor/` (fora do Git) e o manifesto registra
# tamanho e sha256 de cada arquivo — é o que os `SHA256SUMS` de
# packaging/debian/<pacote>/ usam (verificados por scripts/prepare-debian.py).
#
#   ./scripts/stage-vendor.sh <diretorio-de-origem>
#
# A origem precisa conter exatamente:
#   safesign/pkcs11/libaetpkss.so, websigner/bin/websigner,
#   certisign/bin/certisign e certisign/res/ com os oito arquivos da
#   allowlist (auth.glade, cert.png, dir_chooser.glade, file_chooser.glade,
#   p12import.glade, pin.glade, set_password.glade, successbox.glade).
# Symlinks são recusados e arquivos extras em res/ NÃO são copiados.
# Nada é baixado da rede, nada é executado: só cópia e hash.
set -euo pipefail

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
SRC="${1:-}"
DEST="$ROOT/vendor"

refuse() { printf 'stage-vendor: %s\n' "$1" >&2; exit 1; }
[ -n "$SRC" ] || refuse "informe o diretório de origem"
[ "$(id -u)" -ne 0 ] || refuse "não rode como root: o payload é do usuário, não do sistema"
[ -d "$SRC" ] || refuse "origem inexistente: $SRC"

need() { [ -f "$1" ] && [ ! -L "$1" ] || refuse "arquivo ausente ou symlink: $1"; }

need "$SRC/safesign/pkcs11/libaetpkss.so"
need "$SRC/websigner/bin/websigner"
need "$SRC/certisign/bin/certisign"
# Allowlist exata de res/: oito arquivos, todos regulares e sem symlink.
RES_FILES="auth.glade cert.png dir_chooser.glade file_chooser.glade p12import.glade pin.glade set_password.glade successbox.glade"
for f in $RES_FILES; do
    need "$SRC/certisign/res/$f"
done

[ ! -e "$DEST" ] && [ ! -L "$DEST" ] || refuse "vendor existente, preserve os arquivos e use uma árvore limpa"
install -d -m 755 "$DEST/safesign" "$DEST/softplan" "$DEST/certisign/res"

install -m 755 "$SRC/safesign/pkcs11/libaetpkss.so" "$DEST/safesign/libaetpkss.so"
install -m 755 "$SRC/websigner/bin/websigner"       "$DEST/softplan/websigner"
install -m 755 "$SRC/certisign/bin/certisign"       "$DEST/certisign/certisign"
# Só a allowlist entra; arquivos extras em res/ são ignorados, não copiados.
for f in $RES_FILES; do
    install -m 644 "$SRC/certisign/res/$f" "$DEST/certisign/res/$f"
done

python3 - "$DEST" "$SRC" <<'PY'
import hashlib, json, os, sys
dest = sys.argv[1]
src = sys.argv[2]
entries = []
for base, _dirs, files in os.walk(dest):
    for name in sorted(files):
        path = os.path.join(base, name)
        rel = os.path.relpath(path, dest)
        if rel == "MANIFEST.json":
            continue
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        entries.append({"caminho": rel, "sha256": digest.hexdigest(), "tamanho": os.path.getsize(path)})
payload = {"origem": src, "arquivos": entries}
with open(os.path.join(dest, "MANIFEST.json"), "w", encoding="utf-8") as handle:
    json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
    handle.write("\n")
for entry in entries:
    print(f"{entry['sha256']}  {entry['tamanho']:>10}  {entry['caminho']}")
PY
printf '\npayload preparado em %s\n' "$DEST"
printf 'confira o sha256 acima contra packaging/debian/<pacote>/SHA256SUMS\n'
