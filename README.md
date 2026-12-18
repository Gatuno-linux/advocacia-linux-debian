# AdvBr WebSigner 2.1.0 para Debian (fork "advocacia-linux")

Fork do [advbr-websigner](https://github.com/Gatuno-linux/advbr-websigner)
com **código-fonte idêntico** e empacotamento **Debian nativo (`.deb`,
debhelper/dpkg-buildpackage)** no lugar do Arch. Integra localmente o Firefox
com **Softplan Web Signer**, **Certisign WebSigner** e **SafeSign** no Debian
(Xwayland dedicado + mini-WM Xlib). Os componentes proprietários (SafeSign,
Softplan/Lacuna e Certisign) não são redistribuídos pelo Git: são empacotados
localmente a partir de cópias obtidas pelo instalador oficial do AdvBr.

> **Leia primeiro:** [docs/debian.md](docs/debian.md) — mapeamento de
> dependências, modelo de integridade e as pendências herdadas do escopo
> "código intacto" (trechos que ainda chamam `pacman`).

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

Python 3.11 ou posterior. O token USB suportado é o **GD StarSign CUT**
(`1059:0017`), com `pcscd.socket` ativo (`systemctl is-active pcscd.socket`).

### 2. Obter o projeto

```bash
git clone <url-do-fork> advocacia-linux   # ou copie o diretório do projeto
cd advocacia-linux
```

### 3. Preparar o payload proprietário local

Os binários do fornecedor **não estão no Git**. Coloque uma cópia local obtida
do instalador oficial do AdvBr no diretório `vendor/` (ignorado pelo Git):

```bash
./scripts/stage-vendor.sh <diretorio-de-origem>
```

com o layout `vendor/safesign/libaetpkss.so`, `vendor/softplan/websigner`,
`vendor/certisign/certisign` e `vendor/certisign/res/*.glade` + `cert.png`.
Não distribua nem faça commit desses arquivos.

### 4. Preparar as árvores de build (qualquer máquina)

```bash
python3 scripts/prepare-debian.py "$HOME/advocacia-build" --vendor "$PWD/vendor"
```

Isso verifica todos os SHA-256 (fonte contra `orig.sha256`; payload contra
`packaging/debian/*/SHA256SUMS`) e cria em `~/advocacia-build/` o tarball orig
e a árvore de build de cada um dos cinco pacotes. Na primeira vez, registre o
hash da fonte e commite:

```bash
python3 scripts/prepare-debian.py --register-orig-hash
git add packaging/debian/advbr-websigner/orig.sha256 && git commit -m "build(debian): pina hash do tarball orig"
```

### 5. Construir e instalar (somente em Debian/Ubuntu)

```bash
for d in "$HOME/advocacia-build"/advbr-*; do
    (cd "$d" && dpkg-buildpackage -us -uc -b)
done
sudo apt install "$HOME/advocacia-build"/advbr-websigner_*.deb \
    "$HOME/advocacia-build"/advbr-safesign_*.deb \
    "$HOME/advocacia-build"/advbr-softplan_*.deb \
    "$HOME/advocacia-build"/advbr-certisign_*.deb \
    "$HOME/advocacia-build"/advbr-native_*.deb
```

O `override_dh_auto_test` do pacote principal executa a suíte completa de
testes antes de gerar o `.deb`. Em instalação nova, pule a etapa 6; ela só é
necessária se houver arquivos antigos do SafeSign fora do gerenciador de
pacotes — **e a migração ainda é código Arch (ver docs/debian.md §5)**: no
Debian, não rode `advbrctl migrate` até a portabilidade para `dpkg`.

### 6. Conferir manifestos do Firefox

Os pacotes instalam os manifestos de sistema em
`/usr/lib/mozilla/native-messaging-hosts/`. Um manifesto de usuário com o mesmo
nome sombreia o de sistema. Verifique:

```bash
advbrctl check-browser
```

### 7. Configurar a extensão Certisign (SafeSign)

A extensão **Certisign WebSigner** usa o SafeSign de duas formas:

1. **Padrão (recomendada):** em *Certisign WebSigner → Cripto Dispositivos →
   Dispositivos SafeSign AET*, deixe o campo personalizado vazio. A extensão
   encontra `libaetpkss.so.3`, fornecido pelo pacote.
2. **Personalizada:** em *Opções personalizadas*, aponte para
   `/usr/lib/advbr/safesign/libaetpkss.so`.

Use apenas uma das opções para o mesmo driver. Mais detalhes em
[docs/certisign-safesign.md](docs/certisign-safesign.md).

### 8. Verificar a instalação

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

- **Atualizar:** commite a nova fonte, regrave `orig.sha256` se ela mudou,
  gere árvores novas em diretório **novo** e repita a construção/instalação.
  Não reutilize a mesma versão para conteúdo diferente.
- **Remover:**
  ```bash
  sudo apt remove advbr-native advbr-certisign advbr-softplan \
      advbr-safesign advbr-websigner
  ```
- **Rollback:** o fluxo documentado em `docs/rollback.md` é o do Arch
  (package sets com `pacman`); equivalente Debian pendente.

## Documentação

- [Guia do fork Debian](docs/debian.md) — **leitura obrigatória**
- [Instalação detalhada](docs/installation.md), [componentes](docs/components.md), [Certisign/SafeSign](docs/certisign-safesign.md)
- [Configuração](docs/configuration.md), [testes](docs/tests.md) e [arquitetura](docs/architecture.md)
- [Migração](docs/migration.md) e [reversão](docs/rollback.md) — **fluxo Arch, ver ressalvas em docs/debian.md §5**
- [Segurança](SECURITY.md) e [licenciamento](NOTICE)

Receitas e hashes ficam no Git. Os arquivos dos fabricantes e os pacotes
resultantes são locais. Consulte `NOTICE` antes de qualquer distribuição.
