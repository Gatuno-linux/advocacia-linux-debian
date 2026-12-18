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

O layout instalado é o mesmo do Arch (mesmos caminhos em `/usr/lib/advbr`,
`/usr/lib/mozilla/native-messaging-hosts`, `/usr/lib/systemd/user`, links de
compatibilidade da SafeSign). Diferenças conscientes:

- `NOTICE` e `LICENSE` vão para `/usr/share/doc/<pacote>/` (no Arch o NOTICE
  ia para `/usr/share/licenses/`); a licença consta em `debian/copyright`.
- A documentação do pacote principal preserva o subdiretório `docs/`
  (`/usr/share/doc/advbr-websigner/docs/`), para que os links relativos do
  README resolvam no pacote; `AGENTS.md` e docs internos de auditoria não são
  instalados.
- O metapacote `advbr-native` inclui `pcscd`: no Debian o daemon PC/SC é
  pacote separado da biblioteca (`libpcsclite1`); no Arch `pcsclite` dava os dois.

## 2. Mapeamento de dependências Arch → Debian

As dependências dos componentes foram **conferidas contra o `DT_NEEDED` real
dos binários** (`objdump -p`), não apenas traduzidas do PKGBUILD — foi assim
que se descobriram `libgdbm_compat.so.4` e `libstdc++.so.6`, que o mapeamento
inicial havia perdido.

| Arch | Debian | Onde |
| :--- | :--- | :--- |
| `python>=3.11` | `python3 (>= 3.11)` | websigner; no certisign chega de forma transitiva via `advbr-websigner` |
| `xorg-xwayland` | `xwayland` | websigner |
| `libx11` | `libx11-6` | websigner, softplan |
| `binutils` | `binutils` | websigner |
| `p11-kit` | `p11-kit` | websigner/safesign (Recommends), native |
| `ccid` | `ccid` | websigner (Recommends), native |
| `pcsclite` | `pcscd` + `libpcsclite1` | websigner/native (daemon), safesign (lib) |
| `xorg-xauth` | `xauth` | websigner (Recommends) |
| `firefox` | `firefox-esr \| firefox` | native |
| `glibc` | `libc6`; no safesign **`libc6 (>= 2.38)`** | todos os componentes (§6) |
| `gdbm` | `libgdbm6 \| libgdbm6t64` **+ `libgdbm-compat4 \| libgdbm-compat4t64`** | safesign (§6: o Arch `gdbm` fornecia os dois; no Debian são pacotes separados) |
| `libcrypto.so=3-64` / `openssl` | `libssl3 \| libssl3t64` | safesign, softplan |
| `gcc-libs` | `libgcc-s1` **+ `libstdc++6`** | safesign, softplan (o Arch `gcc-libs` fornecia libgcc_s **e** libstdc++) |
| `glib2` | `libglib2.0-0 \| libglib2.0-0t64` | certisign (fornece também libgobject-2.0.so.0) |
| `gtk3` | `libgtk-3-0 \| libgtk-3-0t64` | certisign |
| `zlib` | `zlib1g` | softplan |
| `fontconfig` | `libfontconfig1` | softplan |
| `freetype2` | `libfreetype6` | softplan |
| `umbriel` | **não existe no Debian** | §4 |

As alternativas `nome | nomet64` cobrem as releases com e sem a transição
64-bit time_t: Debian 12/Ubuntu 22.04 usam os nomes sem sufixo; Debian 13/
Ubuntu 24.04 usam os `t64`. Na prática a matriz suportada é a da §6.

## 3. Fluxo de build e modelo de integridade

A construção de `.deb` exige **Debian/Ubuntu com `dpkg-buildpackage` e
debhelper 13** (`sudo apt install dpkg-dev debhelper build-essential`). A
estação CachyOS não tem essas ferramentas; nela rode só a preparação e leve as
árvores para a máquina Debian (ou um container).

```bash
# 1. Payload proprietário (uma vez; vendor/ nunca entra no Git)
./scripts/stage-vendor.sh <diretorio-de-origem>

# 2. Preparação (qualquer máquina com Python 3.11+ + Git; destino NOVO)
python3 scripts/prepare-debian.py "$HOME/advocacia-build" --vendor "$PWD/vendor"

# 3. Construção (somente em Debian/Ubuntu, como usuário comum)
set -e
for pkg in advbr-websigner advbr-safesign advbr-softplan advbr-certisign advbr-native; do
    (cd "$HOME/advocacia-build/$pkg"-*/ && dpkg-buildpackage -us -uc -b)
done

# 4. Instalação
sudo apt install "$HOME/advocacia-build"/advbr-websigner_*.deb \
    "$HOME/advocacia-build"/advbr-safesign_*.deb \
    "$HOME/advocacia-build"/advbr-softplan_*.deb \
    "$HOME/advocacia-build"/advbr-certisign_*.deb \
    "$HOME/advocacia-build"/advbr-native_*.deb
```

Integridade, no mesmo modelo do Arch e com endurecimento pós-auditoria:

- **Fail closed na fonte:** o tarball orig do pacote principal sai de
  `git archive HEAD`; alterações não commitadas **reprovan** a preparação em
  vez de apenas avisar. `vendor/` é a única exceção local (gitignored).
- **Barreira anti-vazamento:** antes de montar qualquer árvore, o script
  reprova se `git ls-files` contiver `vendor/`, `components/`/`pkg/` na raiz,
  binários (`.so`, `.dll`, `.exe`, `.msi`), `.deb` ou tarball orig versionado.
  O `PRUNE` do tarball também exclui `vendor/`, `components/` e `pkg/` da raiz
  por defesa em profundidade (`integrations/components/*.json` é fonte legítima
  e não é afetado).
- **Pacote principal:** o tarball orig é determinístico (metadados zerados,
  ordem fixa; o hash cobre conteúdo **e** modos) e seu SHA-256 é pinado em
  `packaging/debian/advbr-websigner/orig.sha256`, que já vem versionado. Se a
  fonte mudar, a preparação **falha** até o mantenedor revisar e regravar com
  `python3 scripts/prepare-debian.py --register-orig-hash` e commitar. O pin é
  validado em formato (64 hex) e em nome de arquivo. `packaging/` não entra no
  tarball, portanto não há ciclo de hash.
- **Componentes:** cada arquivo do payload é verificado contra
  `packaging/debian/<pacote>/SHA256SUMS` (versionado; cobre conteúdo — os
  modos são fixados por `stage-vendor.sh`: 755 binários, 644 demais). O NOTICE
  faz parte do payload: **se o NOTICE mudar, regenere os quatro SHA256SUMS**.
- `override_dh_auto_test` do pacote principal roda a suíte completa
  (`scripts/run-tests.sh`), `bash -n` e validação de JSON, **com `set -e` nos
  loops** para que falha intermediária não seja mascarada — o `.deb` não sai
  se algo falhar, como no `check()` do PKGBUILD.
- `dh_strip`, `dh_shlibdeps` e `dh_makeshlibs` são desativados nos pacotes de
  componente (paridade com `options=(!strip)`): binário do fornecedor não é
  modificado.

## 4. Umbriel e controle de janela

`umbriel` só existe no CachyOS. No Debian o daemon detecta o compositor e usa
a contingência documentada em `docs/architecture.md`: sem controle externo da
janela, o mini-WM Xlib (`xwm.py`) gerencia foco/scratchpad dentro do Xwayland
dedicado. O exemplo `integrations/umbriel/window-rule.toml` continua sendo
instalado em `/usr/share/advbr-websigner/examples/` apenas como referência —
não há nada a ativar no Debian.

O Softplan/Lacuna nativo continua exigindo `DOTNET_BUNDLE_EXTRACT_BASE_DIR`
gravável e `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` (o .NET 8 embutido rejeita
ICU novo); no Debian 13 o ICU é mais recente que o do Arch, e as variáveis
continuam necessárias e são configuradas pelo próprio código.

## 5. Pendências herdadas do escopo "código intacto" (NÃO portadas)

O fork manteve o código-fonte idêntico ao Arch por decisão de escopo.
Os pontos abaixo **ainda são específicos do Arch** e precisam de portabilidade
para `dpkg-query`/`dpkg-deb` antes de uso pleno no Debian:

1. **`src/advbr_websigner/ctl.py`** — `advbrctl check-packages` chama
   `pacman -Q`/`pacman -Qqo`; sem pacman, o comando falha. Os demais
   `advbrctl check-*` não dependem de pacman.
2. **`src/advbr_websigner/migration.py`** — `advbrctl migrate` usa
   `pacman -Qqo` e `/var/lib/pacman/db.lck` para propriedade e trava. No Debian
   a migração de arquivos antigos do SafeSign **não deve ser usada** até a
   portabilidade; arquivos de pacote são verificados com `dpkg-query -S`.
3. **`src/advbr_websigner/package_sets.py`** e **`scripts/verify-package-set.py`**
   — transição/reversão baseada em `.PKGINFO` e `pacman -Qip/-Qi/-Qkk`;
   sem equivalente Debian ainda. `docs/rollback.md` descreve o fluxo Arch.
4. **`reapply.sh`** — funciona no Debian (instalação em `~/.local`), mas
   `pacman_owner()` devolve vazio sem pacman: a proteção de "não sobrescrever
   arquivo de pacote" fica inativa. Instalações de sistema via `.deb` não são
   tocadas pelo `reapply.sh`.
5. **`src/advbr_websigner/__init__.py`** — docstring ainda diz "Arch
   Linux/CachyOS"; atualizar na portabilidade.

Documentos que descrevem o fluxo Arch e devem ser lidos com essa ressalva:
`docs/migration.md`, `docs/rollback.md`, `docs/AUDIT_HANDOFF*.md`,
`docs/HOMOLOGACAO-2.1.0.md`. `docs/components.md` e
`docs/certisign-safesign.md` são herdados e trazem nota de topo indicando isso.

## 6. Matriz de releases e ABI (medida, não suposta)

Evidência coletada com `objdump` nos binários de `vendor/` e registrada em
`docs/compatibility.md`:

| Binário | Maior GLIBC | Outras exigências |
| :--- | :--- | :--- |
| `libaetpkss.so` (SafeSign) | **GLIBC_2.38** | `libgdbm_compat.so.4`, `libcrypto.so.3`, `libpcsclite.so.1`, `libstdc++.so.6`, `libgcc_s.so.1` |
| `websigner` (Softplan) | GLIBC_2.16 | `libstdc++.so.6`, `libz.so.1`; .NET 8 embutido |
| `cswebsigner` (Certisign) | — | `libgtk-3.so.0`, `libglib-2.0.so.0`, `libgobject-2.0.so.0` |

Consequência: **Debian 13 (glibc 2.41) e Ubuntu 24.04 (2.39) ou posterior**
rodam o conjunto completo. **Debian 12 (2.36) e Ubuntu 22.04 (2.35) não
carregam o SafeSign** — o pacote `advbr-safesign` declara `libc6 (>= 2.38)`
para o `apt` bloquear a instalação nesses sistemas em vez de falhar em runtime.

## 7. Exceções deliberadas de política Debian (pacotes locais)

Estes pacotes são para **uso local**, sem destino a repositório Debian. Duas
escolhas herdadas do layout Arch fogem da política normal e são **mantidas de
propósito**, pois removê-las quebraria compatibilidade sem evidência de que
nada as consome:

- **`advbr-safesign` cria `/pkcs11/adv-br.so`** (diretório de primeiro nível):
  link de compatibilidade para software que procura o driver nesse caminho.
- **`advbr-certisign` cria `/opt/certisign-websigner`**: link para
  `/usr/lib/certisign-websigner` (o binário real fica em `/usr/lib`).

Se um dia houver prova de que nada usa esses caminhos, a remoção deve ser
feita com teste funcional do token — não por conformidade estética.

## 8. Observação sobre o projeto original

Na cópia, dois hashes dos `.SRCINFO` do Arch estavam desatualizados em relação
ao HEAD do projeto original (`integrations/pkcs11/advbr-safesign.module` e
`docs/components.md`, alterados pelo commit `318f9fb` depois da última atualização
das receitas). Os `SHA256SUMS` Debian foram gerados do **estado atual dos
arquivos**; os binários proprietários conferem com as receitas Arch. Recomenda-se
ao mantenedor do projeto original regenerar os `.SRCINFO`.

## 9. Licença e redistribuição

Código próprio sob **MIT License** (LICENSE na raiz; `debian/copyright` dos
pacotes `advbr-websigner` e `advbr-native`), definida pelo autor em
2026-12-18 na publicação do fork. Os componentes proprietários continuam **sem
redistribuição**: não estão no Git e são empacotados apenas localmente
(`vendor/` + pacotes gerados na máquina do usuário). Ver `NOTICE`.
