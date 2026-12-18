# Construção local em Debian / Ubuntu

Tutorial passo a passo para instalar o **AdvBr WebSigner 2.1.0** nativo em
Debian (pacotes `.deb`). Este projeto é um fork do advbr-websigner Arch com o
código-fonte idêntico; as diferenças de empacotamento, o mapeamento de
dependências e as pendências estão em **[docs/debian.md](debian.md)** — leia
antes de começar.

O repositório não redistribui binários proprietários: SafeSign, Softplan e
Certisign são empacotados localmente a partir de cópias obtidas pelo
instalador oficial do AdvBr ou de um diretório privado fornecido pelo usuário.

## 1. Dependências

Na máquina **Debian/Ubuntu** de build e destino:

```bash
sudo apt install dpkg-dev debhelper build-essential python3 \
    xwayland libx11-6 binutils p11-kit ccid pcscd libpcsclite1 \
    xauth firefox-esr
```

O host exige Python 3.11 ou posterior (Debian 12 e 13 atendem). O token
suportado é o GD StarSign CUT (`1059:0017`); confirme
`systemctl is-active pcscd.socket` e `lsusb -d 1059:0017`.

> Não existe pacote `umbriel` no Debian: o controle da janela do Xwayland
> dedicado usa o fallback (mini-WM Xlib). Ver docs/debian.md §4.

## 2. Checkout e payload local

```bash
git clone <url-do-fork> advocacia-linux
cd advocacia-linux
```

Copie os arquivos oficiais dos componentes para `vendor/` (fora do Git), ou use
o auxiliar que confere o layout mínimo e gera o manifesto de hashes:

```bash
./scripts/stage-vendor.sh <diretorio-de-origem>
```

Layout esperado:

```text
vendor/safesign/libaetpkss.so
vendor/softplan/websigner
vendor/certisign/certisign
vendor/certisign/res/{auth.glade,cert.png,dir_chooser.glade,file_chooser.glade,p12import.glade,pin.glade,set_password.glade,successbox.glade}
```

Nunca faça commit de `vendor/` nem de `*.so`/binários proprietários.

## 3. Preparar árvores de build verificadas

Escolha um diretório de build **novo** (o `prepare-debian.py` recusa
diretórios existentes) e rode como usuário comum — pode ser na estação
CachyOS, pois só usa Python 3 + Git:

```bash
python3 scripts/prepare-debian.py "$HOME/advocacia-build" --vendor "$PWD/vendor"
```

Na **primeira execução**, o pin da fonte ainda não existe; gere e commite:

```bash
python3 scripts/prepare-debian.py --register-orig-hash   # grava orig.sha256
git add packaging/debian/advbr-websigner/orig.sha256
git commit -m "build(debian): pina hash do tarball orig 2.1.0"
python3 scripts/prepare-debian.py "$HOME/advocacia-build" --vendor "$PWD/vendor"
```

A preparação **falha** se qualquer hash divergir (fonte ou payload). Se a
mudança foi intencional, revise, atualize `orig.sha256`/`SHA256SUMS` e commite.

## 4. Construir os .deb (somente em Debian/Ubuntu)

```bash
for d in "$HOME/advocacia-build"/advbr-*/; do
    (cd "$d" && dpkg-buildpackage -us -uc -b)
done
```

Ordem sugerida: `advbr-websigner` primeiro, depois `advbr-safesign`,
`advbr-softplan`, `advbr-certisign` e por último o metapacote `advbr-native`.
O pacote principal roda a suíte completa de testes durante o build
(`override_dh_auto_test`); se um teste falhar, o `.deb` não é gerado.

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
as dependências de sistema. Confira a saída do `postinst` do pacote principal.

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
