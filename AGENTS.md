# AGENTS.md — advbr-websigner

> Escopo: host de **Native Messaging** para o Softplan Web Signer / Lacuna WebPKI
> e o Certisign Web Signer. **Fork "advocacia-linux" do advbr-websigner:**
> código-fonte idêntico ao Arch 2.1.0-5, com caminho nativo no **Debian**
> (pacotes `.deb` via debhelper), componentes proprietários instalados por
> pacotes locais. Diferenças e pendências do fork: `docs/debian.md`.
> **Python 3 stdlib apenas** no código próprio. Nenhum ELF, nenhum binário
> proprietário neste repositório.
> Este arquivo descreve o que **existe**, não o que se pretende. Estado
> detalhado: `docs/AUDIT_HANDOFF.md`; política da máquina: `~/AGENTS.md`.

## 1. Arquitetura em uma tela

```text
Firefox ──(stdio: 4 bytes LE + JSON)──> advbr-websigner (cliente)
                 │
                 └──(AF_UNIX, 0600, dono=uid)──> daemon (sessão única)
                                                        │
                        ┌───────────────────────────────┼────────────────────┐
                        ▼                               ▼                    ▼
             backend nativo (componente)      Xwayland dedicado      mini-WM (Xlib)
             (componente nativo)               :70–:79 + xauth        foco/scratchpad
```

- `src/advbr_websigner/` — pacote instalável (`advbr_websigner`, versão em
  `__init__.py`). Módulos: `framing`, `protocol`, `paths`, `security`,
  `display`, `compositor`, `xwm`, `channel`, `backend`, `daemon`, `client`,
  `cli`, `ctl`, `diag`, `errors`, `lifecycle` (fila e cancelamento),
  `pkcs11` (resolução de módulos p11-kit), `components` (manifesto e
  descoberta dos componentes nativos), `migration` (plano/cofre/rollback),
  `firefox` (manifestos/perfis e extensões) e `package_sets` (conjuntos
  aprovados para transição/rollback).
- `bin/advbr-websigner` e `bin/advbrctl` — lançadores finos; localizam a
  biblioteca por `ADVBR_LIB` → `../lib/advbr-websigner` (layout do pacote) →
  `../src` (árvore de trabalho).
- `integrations/` — manifestos de Native Messaging, módulos p11-kit, unidades
  systemd de usuário, regra de janela do Umbriel. **Exemplos não são ativados
  por nada**: quem ativa é o usuário ou `reapply.sh`.
- `packaging/debian/` — receitas debhelper dos cinco pacotes:
  `advbr-websigner` (código próprio, `all`), componentes `advbr-safesign`/
  `advbr-softplan`/`advbr-certisign` (`amd64`) + metapacote `advbr-native`.
  Integridade: `orig.sha256` pina o tarball da fonte; `SHA256SUMS` pina o
  payload de cada componente. Payload do fornecedor vem de
  `scripts/stage-vendor.sh` para `vendor/` (fora do Git); as árvores de build
  são preparadas por `scripts/prepare-debian.py` em diretório FORA do repo.
- `tests/` — `unittest` puro, sem rede, sem PIN, sem token. 275 testes;
  `tests/regression/` cobre cada item da auditoria (A1–A5, M1–M5, B1) e as
  regressões de diagnóstico/SafeSign/Firefox desta finalização.
- Daemons persistentes: `s.sock`/`c.sock` para o navegador, `ctl.sock` ou `cert-ctl.sock` para
  `advbrctl`. O lançador padrão Certisign preserva stdio diretamente. Controle pelo canal do navegador é recusado de propósito.

## 2. Regras que não se negociam

1. **PIN nunca.** Não pedir, não capturar, não registrar, não cachear por conta
   própria, não automatizar tentativa. A janela de PIN é do assinador.
2. **Nada de reenvio de operação sensível.** Assinatura, login e consentimento
   são *não idempotentes*: timeout ou resposta ausente depois do envio resulta
   em `advbr_indeterminate` para o cliente decidir. Repetição automática só para
   operações comprovadamente idempotentes (`getVersion`, `getInfo`).
3. **stdout é do protocolo.** Nenhum diagnóstico em stdout do Native Messaging;
   logs sanitizados em stderr via `diag`/`errors`, sem caminho de usuário,
   sem payload.
4. **Nada de root.** O daemon é de usuário. `dpkg-buildpackage` nunca como root.
5. **Componente proprietário não se redistribui.** SafeSign, Softplan/Lacuna e
   Certisign vêm do instalador oficial do AdvBr. `*.so`, `*.dll`,
   `components/` e `pkg/` estão no `.gitignore` — não force a entrada deles.
6. **Não troque SafeSign por OpenSC** sem prova funcional no token 1059:0017.
7. **Um módulo p11-kit por driver.** Módulo duplicado = cartão duplicado no
   navegador. `advbrctl check-pkcs11` reprova a duplicidade.
8. **Brave Origin fica fora.** Todo módulo do projeto exclui `brave`/`brave-origin`
   em `disable-in`; `advbrctl check-pkcs11` reprova quem não excluir.

## 3. Como trabalhar aqui

```bash
./scripts/run-tests.sh                 # suíte completa (unittest, ~16 s)
python3 scripts/prepare-debian.py --register-orig-hash   # repina a fonte (após revisão)
python3 scripts/prepare-debian.py ~/advocacia-build      # prepara árvores .deb
./scripts/run-tests.sh -v             # com o nome de cada teste
./scripts/run-tests.sh -k daemon      # só o que casa com o padrão
python3 -B -m py_compile src/advbr_websigner/*.py bin/advbr-websigner bin/advbrctl
bash -n reapply.sh && shellcheck reapply.sh scripts/*.sh
layouts de teste em docs/tests.md
```

- Cache de bytecode **fora da árvore**: `PYTHONPYCACHEPREFIX=/tmp/…` (já é o
  padrão dos scripts). Nada de `__pycache__` versionado.
- `advbrctl` valida o ambiente sem alterar nada:
  `status`, `doctor`, `check-deps`, `check-browser`, `check-pcsc`,
  `check-pkcs11`, `check-signer` (`--json` para relato). Códigos de saída em
  `docs/configuration.md`.
- Teste que exige Firefox, token, PIN ou documento real é **manual** e mora em
  `docs/tests.md`; nunca invente resultado para ele.

## 4. Ambiente desta estação (fatos verificados)

- **Contexto do fork:** os fatos abaixo foram verificados na estação
  Arch/CachyOS de origem. O alvo deste fork é **Debian**: `umbriel` não existe
  lá (fallback do mini-WM Xlib, docs/debian.md §4) e o build de `.deb` exige
  máquina Debian/Ubuntu com `dpkg-buildpackage` + debhelper 13 — esta estação
  CachyOS não os tem, então aqui só se prepara e valida estaticamente.
- `ctl.py`, `migration.py` e `package_sets.py` ainda chamam `pacman`
  (escopo "código intacto"); a port para `dpkg-query`/`dpkg-deb` é pendência
  listada em docs/debian.md §5. Não rode `advbrctl migrate` no Debian.

- `LD_LIBRARY_PATH` do AppImage do editor polui o shell: rode comandos de host
  com `env -u LD_LIBRARY_PATH`, senão o resultado é falso.
- Umbriel 1.1.0 tem `umbriel subscribe windows` (JSON com `app_id`, `title`,
  `pid`, `visible`) e `window-toggle-scratchpad`. **Niri não está instalado** e
  não deve ser chamado: o caminho é Umbriel → `none` como fallback.
- Xwayland sobe com `-auth <cookie>` (nunca `-ac`) e `-nolisten tcp`; display
  livre é escolhido **testando** cada número em `:70–:79`, nunca por suposição.
- Softplan/Lacuna nativo exige `DOTNET_BUNDLE_EXTRACT_BASE_DIR` gravável e
  `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` (ICU 78 do Arch é rejeitada pelo
  .NET 8 embutido). Sem isso: `exit 134`.

## 5. Definição de pronto

1. `./scripts/run-tests.sh` verde, contando os testes executados.
2. `py_compile`, `bash -n` e `shellcheck` limpos; JSON válido; `systemd-analyze
   verify` limpo nas unidades.
3. `reapply.sh --check` mostra divergência real e `--dry-run` não escreve nada.
4. Documentação que corresponde ao código — se mudar comportamento, mude
   `docs/` no mesmo commit.
5. Nada de `__pycache__`, `.pyc`, log, captura ou caminho `/home/<usuário>`
   dentro da árvore ou do pacote.

## 6. Não faça / Faça

- **Não** mate o daemon entre comandos: o processo único existe para não repetir
  o PIN e para preservar a sessão do SafeSign/Lacuna.
- **Não** altere timeouts, framing ou o contrato de comandos sem teste e sem
  atualizar `docs/configuration.md`.
- **Não** reescreva o manifesto do Firefox em produção por conveniência:
  `reapply.sh` só grava o manifesto com `--manifest` (sem ele, nem toca).
- **Não** trate pacote construído como prova de assinatura, nem `lsusb` como
  prova de token funcional: isso é **NÃO VERIFICADO** até teste real.
- **Faça** commit pequeno e coerente por assunto. O remoto é público:
  `https://github.com/Gatuno-linux/advocacia-linux-debian` (push autorizado
  pelo dono em 2026-12-18). Código próprio sob MIT (LICENSE); componentes
  proprietários nunca vão para o remoto — o `prepare-debian.py` reprova
  payload versionado antes de qualquer preparação.
