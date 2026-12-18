# Construção local em Debian / Ubuntu

Tutorial passo a passo para instalar o **AdvBr WebSigner 2.1.0** nativo em
Debian (pacotes `.deb`). Este projeto é um fork do advbr-websigner Arch com o
código-fonte idêntico; as diferenças de empacotamento, o mapeamento de
dependências, a matriz de releases e as pendências estão em
**[docs/debian.md](debian.md)** — leia antes de começar.

O repositório não redistribui binários proprietários: SafeSign, Softplan e
Certisign são empacotados **apenas localmente**, a partir de cópias obtidas
pelo instalador oficial do AdvBr ou de um diretório privado fornecido pelo
usuário. Código próprio sob **MIT License** (ver `LICENSE` e `NOTICE`).

## 0. Release suportada (lei primeiro)

O `libaetpkss.so` do SafeSign exige **GLIBC_2.38** (medido com
`objdump -T` no binário; registro em `docs/compatibility.md`):

| Release | glibc | Conjunto completo |
| :--- | :--- | :--- |
| Debian 13 (trixie) | 2.41 | **sim** |
| Ubuntu 24.04 (noble) | 2.39 | **sim** |
| Debian 12 (bookworm) | 2.36 | **não** (SafeSign não carrega) |
| Ubuntu 22.04 (jammy) | 2.35 | **não** (SafeSign não carrega) |

O pacote `advbr-safesign` declara `libc6 (>= 2.38)`, então o `apt` bloqueia a
instalação em releases sem glibc suficiente em vez de falhar em runtime. O
host Python e o Softplan (GLIBC_2.16) rodariam em releases antigas, mas sem o
SafeSign não há leitura do token StarSign — por isso a matriz acima vale para
o conjunto completo.

## 1. Dependências

Na máquina **Debian 13+/Ubuntu 24.04+** de build e destino:

```bash
sudo apt install dpkg-dev debhelper build-essential python3 \
    xwayland libx11-6 binutils p11-kit ccid pcscd libpcsclite1 \
    xauth firefox-esr
```

O host exige Python 3.11 ou posterior. As bibliotecas com sufixo `t64`
(`libssl3t64`, `libglib2.0-0t64`, `libgtk-3-0t64`, `libgdbm6t64`,
`libgdbm-compat4t64`) são puxadas automaticamente pelas dependências
alternadas declaradas nos `.deb` — não é preciso instalá-las à mão.

O token suportado é o GD StarSign CUT (`1059:0017`); confirme
`systemctl is-active pcscd.socket` e `lsusb -d 1059:0017`.

> Não existe pacote `umbriel` no Debian: o controle da janela do Xwayland
> dedicado usa a contingência (mini-WM Xlib). Ver docs/debian.md §4.

## 2. Obtenção do código e payload local

```bash
git clone https://github.com/Gatuno-linux/advocacia-linux-debian.git
cd advocacia-linux-debian
```

Copie os arquivos oficiais dos componentes para `vendor/` (fora do Git), ou use
o auxiliar, que confere a allowlist exata, recusa symlinks e gera o manifesto
de hashes:

```bash
./scripts/stage-vendor.sh <diretorio-de-origem>
```

Layout esperado (a allowlist é exatamente esta; extras em `res/` não são
copiados):

```text
vendor/safesign/libaetpkss.so
vendor/softplan/websigner
vendor/certisign/certisign
vendor/certisign/res/{auth.glade,cert.png,dir_chooser.glade,file_chooser.glade,p12import.glade,pin.glade,set_password.glade,successbox.glade}
```

Nunca faça commit de `vendor/` nem de `*.so`/binários proprietários. O
`prepare-debian.py` reprova a preparação se encontrar esse tipo de arquivo
versionado por acidente.

## 3. Preparar árvores de build verificadas

Escolha um diretório de build **novo** (o `prepare-debian.py` recusa
diretórios existentes) e rode como usuário comum — pode ser na estação
CachyOS, pois só usa Python 3.11+ + Git:

```bash
python3 scripts/prepare-debian.py "$HOME/advocacia-build" --vendor "$PWD/vendor"
```

A preparação **falha** (fail closed) se:

- houver alterações não commitadas na árvore Git — o tarball orig sai de
  `git archive HEAD`, então commite antes (ou use `--ref <commit>`);
- o SHA-256 da fonte divergir de `packaging/debian/advbr-websigner/orig.sha256`;
- qualquer arquivo do payload divergir de `packaging/debian/<pacote>/SHA256SUMS`;
- `git ls-files` contiver binário proprietário, `vendor/`, `.deb` ou tarball
  orig versionado por acidente.

> **Nota do mantenedor:** `orig.sha256` e os `SHA256SUMS` já vêm versionados.
> Quando a fonte mudar intencionalmente, rode
> `python3 scripts/prepare-debian.py --register-orig-hash`, revise o diff e
> commite o novo hash; se o NOTICE ou o payload mudarem, atualize também os
> `SHA256SUMS` dos componentes. Depois de qualquer falha, use um destino novo.

## 4. Construir os .deb (somente em Debian/Ubuntu)

```bash
set -e
for pkg in advbr-websigner advbr-safesign advbr-softplan advbr-certisign advbr-native; do
    (cd "$HOME/advocacia-build/$pkg"-*/ && dpkg-buildpackage -us -uc -b)
done
```

O glob `"$pkg"-*/` casa somente o diretório da árvore (os tarballs
`*_*.orig.tar.xz` ficam de fora) e `set -e` propaga a falha de qualquer build
intermediário. Ordem sugerida: `advbr-websigner` primeiro e o metapacote
`advbr-native` por último. O pacote principal roda a suíte completa de testes
durante o build (`override_dh_auto_test`, com `set -e` também nos loops de
`bash -n` e JSON); se um teste falhar, o `.deb` não é gerado.

Os artefatos (`.deb`, `.buildinfo`, `.changes`) ficam em
`~/advocacia-build/`, um nível acima de cada árvore.

## 5. Instalar

```bash
sudo apt install "$HOME/advocacia-build"/advbr-websigner_*.deb \
    "$HOME/advocacia-build"/advbr-safesign_*.deb \
    "$HOME/advocacia-build"/advbr-softplan_*.deb \
    "$HOME/advocacia-build"/advbr-certisign_*.deb \
    "$HOME/advocacia-build"/advbr-native_*.deb
```

O `apt install` com caminhos resolve as dependências entre os cinco pacotes e
as de sistema (incluindo as alternativas `nome | nomet64` da release). Confira
a saída do `postinst` do pacote principal.

## 6. Migração de arquivos antigos do SafeSign (ATENÇÃO)

`advbrctl migrate` é código **Arch** (usa `pacman -Qqo` e a trava em
`/var/lib/pacman/db.lck`). **Não rode no Debian** até a portabilidade para
`dpkg-query` estar pronta (docs/debian.md §5). Se vier de instalação manual
antiga, inventarie os arquivos com `dpkg-query -S <caminho>` antes de qualquer
movimentação manual.

## 7. Conferir manifestos do Firefox

Os pacotes instalam os manifestos de sistema em
`/usr/lib/mozilla/native-messaging-hosts/`. Um manifesto de usuário com o mesmo
nome sombreia o de sistema (pode apontar para um lançador antigo). Verifique:

```bash
advbrctl check-browser
```

Se houver manifestos locais conhecidos em `~/.mozilla/native-messaging-hosts/`,
faça backup antes de removê-los; `scripts/firefox-native.py --apply` só trata
os locais conhecidos do padrão e recusa o que não reconhece. Nunca edite bancos
internos do Firefox.

## 8. Verificar a instalação

```bash
advbrctl doctor
advbrctl check-native
advbrctl check-browser
advbrctl check-pcsc
advbrctl check-pkcs11
advbrctl check-isolation
advbrctl check-signer
```

`advbrctl check-packages` ainda exige pacman (pendência documentada). Resultado
esperado dos demais: sem `FALHA`; avisos de Firefox fechado são normais.
Reabra o Firefox e faça um **teste real** de leitura de certificado/assinatura
com o token: pacote construído não é prova de assinatura funcional, e `lsusb`
não é prova de token funcional.

## Remoção

```bash
sudo apt remove advbr-native advbr-certisign advbr-softplan \
    advbr-safesign advbr-websigner
```

O conffile `/etc/pkcs11/modules/advbr-safesign.module` é preservado na remoção
e só sai com `apt purge advbr-safesign` (comportamento padrão de conffiles Debian).
