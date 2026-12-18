# AdvBr WebSigner 2.1.0 para Debian (fork "advocacia-linux-debian")

Fork do [advbr-websigner](https://github.com/Gatuno-linux/advbr-websigner)
com **código-fonte idêntico** e empacotamento **Debian nativo (`.deb`,
debhelper/dpkg-buildpackage)** no lugar do Arch. Integra localmente o Firefox
com **Softplan Web Signer**, **Certisign WebSigner** e **SafeSign** no Debian
(Xwayland dedicado + mini-WM Xlib). Os componentes proprietários (SafeSign,
Softplan/Lacuna e Certisign) não são versionados nem redistribuídos pelo Git:
são empacotados **apenas localmente**, a partir de cópias obtidas pelo
instalador oficial do AdvBr.

**Licença do código próprio: MIT** (ver [LICENSE](LICENSE) e [NOTICE](NOTICE)).

> **Leia primeiro:** [docs/debian.md](docs/debian.md) — matriz de releases
> (o SafeSign exige **GLIBC_2.38**: só **Debian 13+ / Ubuntu 24.04+** rodam o
> conjunto completo), mapeamento de dependências, modelo de integridade e as
> pendências herdadas do escopo "código intacto" (trechos que ainda chamam
> `pacman`).

## Tutorial de instalação no Debian

> Os comandos abaixo instalam o código próprio e os componentes proprietários
> localmente. Não rode `dpkg-buildpackage` como root e não versione `vendor/`.
> A construção dos `.deb` acontece em máquina **Debian/Ubuntu** (a estação
> CachyOS não tem `dpkg`/`debhelper`); a preparação pode ser feita aqui.

### 1. Pré-requisitos (na máquina Debian de build/destino)

```bash
sudo apt install dpkg-dev debhelper build-essential python3 \
    xwayland libx11-6 binutils p11-kit ccid pcscd xauth firefox-esr
```

Python 3.11 ou posterior. **Release:** Debian 13 (trixie) ou Ubuntu 24.04
(noble) ou posterior — o `libaetpkss.so` do SafeSign exige GLIBC_2.38 e não
carrega no Debian 12 (glibc 2.36) nem no Ubuntu 22.04 (2.35); detalhes e
evidência em [docs/debian.md](docs/debian.md) §6. As bibliotecas com sufixo
`t64` entram sozinhas como dependência dos `.deb`.

O token USB suportado é o **GD StarSign CUT** (`1059:0017`), com
`pcscd.socket` ativo (`systemctl is-active pcscd.socket`).

### 2. Obter o projeto

```bash
git clone https://github.com/Gatuno-linux/advocacia-linux-debian.git
cd advocacia-linux-debian
```

### 3. Preparar o payload proprietário local

Os binários do fornecedor **não estão no Git**. Com uma cópia local obtida do
instalador oficial do AdvBr:

```bash
./scripts/stage-vendor.sh <diretorio-de-origem>
```

O script exige a allowlist exata (3 binários + 8 arquivos de `res/`), recusa
symlinks e gera `vendor/MANIFEST.json` com os hashes. Não distribua nem faça
commit de `vendor/`.

### 4. Preparar as árvores de build (qualquer máquina com Python 3.11+ e Git)

```bash
python3 scripts/prepare-debian.py "$HOME/advocacia-build" --vendor "$PWD/vendor"
```

Isso verifica todos os SHA-256 (fonte contra `orig.sha256`; payload contra
`packaging/debian/*/SHA256SUMS`) e cria em `~/advocacia-build/` o tarball orig
e a árvore de build de cada um dos cinco pacotes. A preparação **falha** se a
árvore Git tiver alterações não commitadas ou se qualquer hash divergir — use
sempre um diretório de destino **novo**.

> **Nota do mantenedor (não é passo do usuário):** `orig.sha256` já vem
> versionado. Só regenere com
> `python3 scripts/prepare-debian.py --register-orig-hash` quando a fonte
> mudar intencionalmente, revise o diff e commite o novo hash — e atualize
> `packaging/debian/*/SHA256SUMS` se o payload ou o NOTICE mudarem.

### 5. Construir (somente em Debian/Ubuntu, como usuário comum)

```bash
set -e
for pkg in advbr-websigner advbr-safesign advbr-softplan advbr-certisign advbr-native; do
    (cd "$HOME/advocacia-build/$pkg"-*/ && dpkg-buildpackage -us -uc -b)
done
```

O glob `"$pkg"-*/` casa só o diretório da árvore (os tarballs
`*_*.orig.tar.xz` ficam de fora), e `set -e` impede que a falha de um build
intermediário passe despercebida. O `override_dh_auto_test` do pacote
principal executa a suíte completa de testes antes de gerar o `.deb`; os
artefatos (`.deb`, `.buildinfo`, `.changes`) ficam em `~/advocacia-build/`.

### 6. Instalar

```bash
sudo apt install "$HOME/advocacia-build"/advbr-websigner_*.deb \
    "$HOME/advocacia-build"/advbr-safesign_*.deb \
    "$HOME/advocacia-build"/advbr-softplan_*.deb \
    "$HOME/advocacia-build"/advbr-certisign_*.deb \
    "$HOME/advocacia-build"/advbr-native_*.deb
```

> **Migração de instalação antiga:** `advbrctl migrate` é código **Arch**
> (usa `pacman`) e **não deve ser rodado no Debian** até a portabilidade para
> `dpkg` (docs/debian.md §5). Se houver arquivos antigos do SafeSign fora do
> gerenciador de pacotes, inventarie com `dpkg-query -S <caminho>` antes de
> qualquer movimentação manual.

### 7. Conferir manifestos do Firefox

Os pacotes instalam os manifestos de sistema em
`/usr/lib/mozilla/native-messaging-hosts/`. Um manifesto de usuário com o mesmo
nome sombreia o de sistema. Verifique:

```bash
advbrctl check-browser
```

### 8. Configurar a extensão Certisign (SafeSign)

A extensão **Certisign WebSigner** usa o SafeSign de duas formas:

1. **Padrão (recomendada):** em *Certisign WebSigner → Cripto Dispositivos →
   Dispositivos SafeSign AET*, deixe o campo personalizado vazio. A extensão
   encontra `libaetpkss.so.3`, fornecido pelo pacote.
2. **Personalizada:** em *Opções personalizadas*, aponte para
   `/usr/lib/advbr/safesign/libaetpkss.so`.

Use apenas uma das opções para o mesmo driver. Mais detalhes em
[docs/certisign-safesign.md](docs/certisign-safesign.md).

### 9. Verificar a instalação

```bash
advbrctl doctor
advbrctl check-native
advbrctl check-browser
advbrctl check-pcsc
advbrctl check-pkcs11
advbrctl check-isolation
advbrctl check-signer
```

`advbrctl check-packages` e `advbrctl migrate` **ainda exigem pacman**
(pendência de portabilidade, docs/debian.md §5). Resultado esperado dos demais:
sem `FALHA`. Reabra o Firefox e faça um teste real de leitura de
certificado/assinatura com o token — pacote construído **não** é prova de
assinatura funcional.

## Atualização e remoção

- **Atualizar:** commite a nova fonte, regenere `orig.sha256` (e os
  `SHA256SUMS`, se houver mudança de payload/NOTICE), gere árvores novas em
  diretório **novo** e repita a construção/instalação. Não reutilize a mesma
  versão para conteúdo diferente.
- **Remover:**
  ```bash
  sudo apt remove advbr-native advbr-certisign advbr-softplan \
      advbr-safesign advbr-websigner
  ```
- **Reversão:** o fluxo documentado em `docs/rollback.md` é o do Arch
  (package sets com `pacman`); equivalente Debian pendente.

## Documentação

- [Guia do fork Debian](docs/debian.md) — **leitura obrigatória**
- [Instalação detalhada](docs/installation.md), [componentes](docs/components.md), [Certisign/SafeSign](docs/certisign-safesign.md)
- [Configuração](docs/configuration.md), [testes](docs/tests.md) e [arquitetura](docs/architecture.md)
- [Migração](docs/migration.md) e [reversão](docs/rollback.md) — **fluxo Arch, ver ressalvas em docs/debian.md §5**
- [Segurança](SECURITY.md), [licença](LICENSE) e [NOTICE](NOTICE)

Receitas e hashes ficam no Git. Os arquivos dos fabricantes e os pacotes
resultantes são locais. Consulte `NOTICE` antes de qualquer distribuição.
