# Empacotamento Debian (.deb) — guia do fork

Este projeto é um fork do **advbr-websigner 2.1.0-5 (Arch/CachyOS)** com o
**código-fonte idêntico** e o empacotamento trocado de PKGBUILD/makepkg para
**debhelper/dpkg-buildpackage**. Este documento é a referência canônica das
diferenças; o tutorial de instalação está em `docs/installation.md`.

## 1. Pacotes

| Pacote | Arquitetura | Versão Debian | Base Arch |
| :--- | :--- | :--- | :--- |
| `advbr-websigner` | `all` | `2.1.0-1` | `2.1.0-5` |
| `advbr-safesign` | `amd64` | `20261203-1` | `20261203-3` |
| `advbr-softplan` | `amd64` | `20261203-1` | `20261203-2` |
| `advbr-certisign` | `amd64` | `20261203-1` | `20261203-2` |
| `advbr-native` (metapacote) | `all` | `1-1` | `1-3` |

Layout instalado é o mesmo do Arch (mesmos caminhos em `/usr/lib/advbr`,
`/usr/lib/mozilla/native-messaging-hosts`, `/usr/lib/systemd/user`, links de
compatibilidade da SafeSign). Duas diferenças consciente:

- `NOTICE` vai para `/usr/share/doc/<pacote>/NOTICE` (no Arch ia para
  `/usr/share/licenses/`); a licença consta em `debian/copyright`.
- O metapacote `advbr-native` inclui `pcscd`: no Debian o daemon PC/SC é
  pacote separado da biblioteca (`libpcsclite1`); no Arch `pcsclite` dava os dois.

## 2. Mapeamento de dependências Arch → Debian

| Arch | Debian | Onde |
| :--- | :--- | :--- |
| `python>=3.11` | `python3 (>= 3.11)` | websigner, certisign |
| `xorg-xwayland` | `xwayland` | websigner |
| `libx11` | `libx11-6` | websigner, softplan |
| `binutils` | `binutils` | websigner |
| `p11-kit` | `p11-kit` | websigner (Recommends), safesign (Recommends), native |
| `ccid` | `ccid` | websigner (Recommends), native |
| `pcsclite` | `pcscd` + `libpcsclite1` | websigner/native (daemon), safesign (lib) |
| `xorg-xauth` | `xauth` | websigner (Recommends) |
| `firefox` | `firefox-esr \| firefox` | native |
| `glibc` | `libc6` | safesign, softplan, certisign |
| `gdbm` | `libgdbm6` | safesign |
| `libcrypto.so=3-64` / `openssl` | `libssl3` | safesign, softplan |
| `gcc-libs` | `libgcc-s1` | safesign, softplan |
| `glib2` | `libglib2.0-0` | certisign |
| `gtk3` | `libgtk-3-0` | certisign |
| `zlib` | `zlib1g` | softplan |
| `fontconfig` | `libfontconfig1` | softplan |
| `freetype2` | `libfreetype6` | softplan |
| `umbriel` | **não existe no Debian** | ver §4 |

## 3. Fluxo de build e modelo de integridade

A construção de `.deb` exige **Debian/Ubuntu com `dpkg-buildpackage` e
debhelper 13** (`sudo apt install dpkg-dev debhelper build-essential`). A
estação CachyOS não tem essas ferramentas; nela rode só a preparação e leve as
árvores para a máquina Debian (ou um container).

```bash
# 1. Payload proprietário (uma vez; vendor/ nunca entra no Git)
./scripts/stage-vendor.sh <diretorio-de-origem>

# 2. Preparação (qualquer máquina com Python 3 + Git)
python3 scripts/prepare-debian.py "$HOME/advocacia-build" --vendor "$PWD/vendor"

# 3. Construção (somente em Debian/Ubuntu, como usuário comum)
cd "$HOME/advocacia-build/advbr-websigner-2.1.0" && dpkg-buildpackage -us -uc -b
# ... repita para advbr-safesign, advbr-softplan, advbr-certisign, advbr-native

# 4. Instalação
sudo apt install "$HOME/advocacia-build"/advbr-{websigner,safesign,softplan,certisign,native}_*.deb
```

Integridade, no mesmo modelo do Arch:

- **Pacote principal:** o tarball orig é determinístico (metadados zerados,
  ordem fixa) e seu SHA-256 é pinado em
  `packaging/debian/advbr-websigner/orig.sha256`. Se a fonte mudar, a
  preparação **falha** até você revisar e regravar com
  `python3 scripts/prepare-debian.py --register-orig-hash` e commitar.
  `packaging/` não entra no tarball, portanto não há ciclo de hash.
- **Componentes:** cada arquivo do payload é verificado contra
  `packaging/debian/<pacote>/SHA256SUMS` (versionado). Divergência = falha.
  Os tarballs orig dos componentes não são pinados individualmente porque o
  payload já é pinado arquivo a arquivo.
- `override_dh_auto_test` do pacote principal roda a suíte completa
  (`scripts/run-tests.sh`), `bash -n` e validação de JSON — o `.deb` não sai
  se um teste falhar, como no `check()` do PKGBUILD.
- `dh_strip`, `dh_shlibdeps` e `dh_makeshlibs` são desativados nos pacotes de
  componente (paridade com `options=(!strip)`): binário do fornecedor não é
  modificado.

## 4. Umbriel e controle de janela

`umbriel` só existe no CachyOS. No Debian o daemon detecta o compositor e cai
no fallback documentado em `docs/architecture.md`: sem controle externo da
janela, o mini-WM Xlib (`xwm.py`) gerencia foco/scratchpad dentro do Xwayland
dedicado. O exemplo `integrations/umbriel/window-rule.toml` continua sendo
instalado em `usr/share/advbr-websigner/examples/` apenas como referência —
não há nada a ativar no Debian.

O Softplan/Lacuna nativo continua exigindo `DOTNET_BUNDLE_EXTRACT_BASE_DIR`
gravável e `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` (o .NET 8 embutido rejeita
ICU novo); no Debian 12/13 o ICU é mais antigo que o 78 do Arch, mas as
variáveis continuam necessárias e são configuradas pelo próprio código.

## 5. Pendências herdadas do escopo "código intacto" (NÃO portadas)

O fork manteve o código-fonte idêntico ao Arch por decisão de escopo.
Os pontos abaixo **ainda são específicos do Arch** e precisam de port para
`dpkg-query`/`dpkg-deb` antes de uso pleno no Debian:

1. **`src/advbr_websigner/ctl.py`** — `advbrctl check-packages` chama
   `pacman -Q`/`pacman -Qqo`; sem pacman, o comando falha. Os demais
   `advbrctl check-*` não dependem de pacman.
2. **`src/advbr_websigner/migration.py`** — `advbrctl migrate` usa
   `pacman -Qqo` e `/var/lib/pacman/db.lck` para Ownership e trava. No Debian
   a migração de arquivos antigos do SafeSign **não deve ser usada** até a
   port; arquivos de pacote são verificados com `dpkg-query -S`.
3. **`src/advbr_websigner/package_sets.py`** e **`scripts/verify-package-set.py`**
   — transição/rollback baseado em `.PKGINFO` e `pacman -Qip/-Qi/-Qkk`;
   sem equivalente Debian ainda. `docs/rollback.md` descreve o fluxo Arch.
4. **`reapply.sh`** — funciona no Debian (instalação em `~/.local`), mas
   `pacman_owner()` devolve vazio sem pacman: a proteção de "não sobrescrever
   arquivo de pacote" fica inativa. Instalações de sistema via `.deb` não são
   tocadas pelo `reapply.sh`.
5. **`src/advbr_websigner/__init__.py`** — docstring ainda diz "Arch
   Linux/CachyOS"; atualizar na portabilidade.

Documentos que descrevem o fluxo Arch e devem ser relidos com essa ressalva:
`docs/migration.md`, `docs/rollback.md`, `docs/AUDIT_HANDOFF*.md`,
`docs/HOMOLOGACAO-2.1.0.md`.

## 6. Observação sobre o projeto original

Na cópia, dois hashes dos `.SRCINFO` do Arch estavam desatualizados em relação
ao HEAD do projeto original (`integrations/pkcs11/advbr-safesign.module` e
`docs/components.md`, alterados pelo commit `318f9fb` depois da última atualização
das receitas). Os `SHA256SUMS` Debian foram gerados do **estado atual dos
arquivos**; os binários proprietários conferem com as receitas Arch. Recomenda-se
ao mantenedor do projeto original regenerar os `.SRCINFO`.
