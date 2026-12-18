# AUDIT HANDOFF — advbr-websigner 2.1.0

Entrega para a auditoria independente do **Codex**. Números, hashes e comandos
abaixo saíram de execução real nesta árvore. Onde não houve verificação, está
escrito **NÃO VERIFICADO** — nada de "deve funcionar".

- Data: 14/12/2026 · Executor: Mistral Vibe Desktop (DeepSeek V4.1), Code Local
- Auditor final: OpenAI Codex / ChatGPT Desktop — **aprovação reservada a ele**
- Handoff anterior: `docs/AUDIT_HANDOFF_2.0.1.md` (itens A1–A5, M1–M5, B1 e D1)

---

## 1–4. Commits, branch e tags

| Papel | Referência |
|---|---|
| Commit inicial (referência do Codex) | `5451d4eba98f2d30267bdf92d0675b3f4f47184b` (`v2.0.0-4`, `main`) |
| Branch de desenvolvimento | `feat/native-arch-2.1` |
| 2.0.1 — correções da auditoria | `8e76072` |
| 2.0.1 — D1 (reserva de display) | `b3f40b1` |
| 2.0.1 — empacotamento + handoff | `77d6b88` (tag `v2.0.1-rc.1`) |
| **2.1.0 — componentes nativos, migração, pacotes** | `7347d35` |
| 2.1.0 — este documento | commit seguinte; hash em `dist/CHECKSUMS-2.1.0.txt` (fora do Git) |
| Tags locais | `v2.0.1-rc.1`, `v2.1.0-rc.1` |
| `main` | **intocada**; nenhum push, nenhum merge |

Sem referência circular: o tarball de fonte é determinístico e exclui
`packaging/` e `docs/AUDIT_HANDOFF*.md`.

## 5–7. Arquivos

**Criados (2.1.0):** `src/advbr_websigner/components.py`,
`src/advbr_websigner/migration.py`, `bin/advbr-certisign`,
`integrations/components/{websigner,certisign}.json`, `docs/components.md`,
`tests/integration/test_native_components.py`,
`packaging/arch/{advbr-safesign,advbr-softplan,advbr-certisign,advbr-native}/{PKGBUILD,.SRCINFO}`,
`scripts/stage-vendor.sh`, `docs/AUDIT_HANDOFF_2.1.0.md`.

**Modificados:** `src/advbr_websigner/{backend,ctl,paths,__init__}.py`,
`reapply.sh`, `.gitignore`, `README.md`, `CHANGELOG.md`, `AGENTS.md`,
`docs/{architecture,installation,migration,rollback,configuration,benchmarks,compatibility,tests}.md`,
`packaging/arch/advbr-websigner/{PKGBUILD,.SRCINFO}`.

**Removidos:** nenhum arquivo do projeto. Um `git reset --soft` foi usado antes
do push inexistente para tirar do índice 14 arquivos do fornecedor que o
`makepkg` havia copiado para dentro de `packaging/`; os objetos foram podados
(`git gc --prune=now`) e hoje `git log --all -- 'packaging/arch/*/cswebsigner'`
não devolve nada. `size-pack` do repositório: 270 KiB.

## 8. Arquitetura resultante

```text
Firefox ──stdio──> host NM ──AF_UNIX──> daemon
                                          ├── components.discover(name)  → component.json
                                          ├── backend nativo (sem legado) | legado (rollback)
                                          ├── lifecycle (fila, prazo, cancelamento)
                                          ├── Xwayland :70–:79 (flock por display)
                                          └── mini-WM
advbrctl ──ctl.sock──> administração + migrate (plano/cofre/rollback)
```

Layout nativo instalado pelos pacotes:

```text
/usr/bin/advbr-websigner, /usr/bin/advbrctl, /usr/bin/advbr-certisign
/usr/lib/advbr-websigner/advbr_websigner/*.py
/usr/lib/advbr/components/websigner/{bin/websigner,component.json}
/usr/lib/advbr/components/certisign/component.json
/usr/lib/certisign-websigner/{cswebsigner,res/*.glade}   + link /opt/certisign-websigner
/usr/lib/advbr/safesign/libaetpkss.so                    + link /usr/lib/libaetpkss.so
/etc/pkcs11/modules/advbr-safesign.module
```

## 9–12. Matriz A1–A5, M1–M5, B1 (+D1)

Detalhe completo em `docs/audit-remediation.md` (causa, evidência, correção,
teste). Resumo do estado final:

| ID | Causa raiz | Correção | Teste | Estado |
|---|---|---|---|---|
| A1 | execução sem reavaliar parada/expiração | `lifecycle.py` com 3 portões antes e depois da trava | `QueueLifecycleTests` | CORRIGIDO |
| A2 | escrita bloqueante, `poll()` como prova, framing escapando | `select`+prazo, drenagem, erro contido | `CommunicationTests` | CORRIGIDO |
| A3 | pedido novo descartado | último estado vence + geração de sessão | `WindowSyncTests` | CORRIGIDO |
| A4 | Certisign usando o comando da Softplan; nativo não verificado caindo no backend legado em silêncio | comando por fornecedor, erro explícito, **pacote nativo com caminho correto** | `test_backend_*`, `NativeManifest*` | CORRIGIDO; execução nativa **NÃO VERIFICADA** com PIN |
| A5 | SafeSign fora do pacman, rollback incompleto | pacote `advbr-safesign` + `migration.py` (cofre, hash, link, rollback) | `MigrationTests` (7) | CORRIGIDO |
| M1 | `shutdown` no socket do systemd | `close_listening(owned=…)` + `WakePipe` | `SystemdSocketTests` | CORRIGIDO |
| M2 | duplicidade por nome, Brave por substring | `pkcs11.py` por inode/`remote`/precedência | `DiagnosticsTests` | CORRIGIDO |
| M3 | canal único, credencial opcional | `ctl.sock`, falha fechada, componente validado | `ChannelSeparationTests` | CORRIGIDO |
| M4 | ambiente herdado, stderr cru | lista de permissão, leitura sanitizada, sem root | `test_ambiente_*` | CORRIGIDO |
| M5 | dry-run escrevia, argumentos descartados | dry-run só leitura, `filter_browser_arguments` | `InstallerTests`, `ArgumentTests` | CORRIGIDO |
| B1 | órfão por cmdline, tarball sem testes | `PidTracker` (PID+`starttime`), suíte no `check()` | `OrphanTrackingTests` | CORRIGIDO |
| D1 | display entregue a dois processos | `flock` por display + PID do lock como prova de posse | `DisplayClaimTests` (4) | CORRIGIDO |

## 13–15. Dependências, origem e licenciamento

| Pacote | depends | Origem do conteúdo | Licença declarada |
|---|---|---|---|
| `advbr-websigner` | `python`, `xorg-xwayland` | código deste repositório | `LicenseRef-Undetermined` (autoria não definida pelo dono) |
| `advbr-safesign` | `gdbm`, `openssl-3`, `pcsclite`, `gcc-libs` | `vendor/safesign/libaetpkss.so` | `LicenseRef-Proprietary-Vendor` |
| `advbr-softplan` | `glibc`, `zlib`, `gcc-libs` | `vendor/softplan/websigner` | idem |
| `advbr-certisign` | `glibc`, `gtk3` | `vendor/certisign/{certisign,res/*}` | idem |
| `advbr-native` | os quatro acima | — | idem |

`openssl-3` foi descoberto, não adivinhado: `libaetpkss.so` precisa de
`libcrypto.so.3` e `pacman -Qo /usr/lib/libcrypto.so.3` responde
`openssl-3 3.5.10-1.1` (o pacote `openssl` desta estação é 4.x e fornece
`libcrypto.so=4-64`). Termos do fornecedor **não foram localizados**; nada é
redistribuído e nada de terceiro entrou no Git.

## 16–19. Pacotes, hashes, makepkg e namcap

```text
dist/advbr-websigner-2.1.0.tar.zst                    149 952 B  e1ee4b3e651a1dfec28cbc08c3ed8b94cf1feabc0fedc477f0be36fb759ce608
advbr-websigner-2.1.0-1-any.pkg.tar.zst               116 747 B  aeac77e4a1fdeb35552c764fab2d098a6ddb8601146937a8b4f954283c31b81e
advbr-safesign-20261203-1-x86_64.pkg.tar.zst          571 574 B  76506f48d4da1297698a8d7cc556952f4c231346ee84e5eba73629724c2bd481
advbr-softplan-20261203-1-x86_64.pkg.tar.zst       52 988 040 B  e62246389b5e75a6120d4a1aad54be78396c1a545c628898f6320b036b162fec
advbr-certisign-20261203-1-x86_64.pkg.tar.zst         769 805 B  563e33aedd48e78ca25a2a3673d2a9ca9aba2c10e55d9ec7c4ecc55e67d64a85
advbr-native-1-1-any.pkg.tar.zst                       16 132 B  2ed99ced5bf4b28c5a9cfdf2d09c2485013b33bf94bc68870febcfb9983ce8c2
```

- `makepkg --printsrcinfo` de cada pacote foi gravado no `.SRCINFO` versionado;
  `diff` contra o gerado não acusa diferença.
- `advbr-websigner` construído com `check()` real: `Ran 224 tests in 25.929s` +
  `OK`, `==> Finished making`.
- Os quatro pacotes de componente foram construídos com
  `BUILDDIR=/tmp/... PKGDEST=/tmp/...`; `advbr-native` exigiu `--nodeps`
  (nenhum componente está instalado na estação, e produção não foi tocada) —
  **é uma exceção declarada**, não um build "aprovado por nodeps": o metapacote
  não tem etapa de build.
- `namcap PKGBUILD`: sem achados. `namcap` dos pacotes:
  - `advbr-safesign`: `W` FULL RELRO (binário do fornecedor) — nada a fazer sem
    remendar binário, proibido;
  - `advbr-softplan`: sem achados;
  - `advbr-certisign`: `W` RELRO/PIE/unstripped (propriedades do binário);
  - `advbr-native`: sem achados;
  - `advbr-websigner`: `W` `xorg-xwayland` possivelmente desnecessário (falso
    positivo: pacote `any`, o Xwayland é usado em runtime).

## 20–21. Testes e benchmarks

```text
./scripts/run-tests.sh   →  Ran 224 tests in 25.929s  OK
./scripts/run-tests.sh   →  Ran 224 tests in 26.003s  OK
./scripts/run-tests.sh   →  Ran 224 tests in 25.514s  OK
```

Executados **224**, aprovados **224**, falhas **0**, ignorados **0**.
Distribuição: 18 framing · 16 protocol · 18 security · 15 display · 12 channel ·
20 compositor · 12 client · 25 daemon · 8 daemon_process · 10 end_to_end ·
6 xwayland_live · 19 native_components · 45 regression.

Benchmarks desta rodada: tamanho de fonte/pacote e tempo de suíte por versão —
tabela em `docs/benchmarks.md`. **Latência de `getVersion` comparando as três
versões: NÃO VERIFICADO** (a medição saiu inválida por interferência do
`PATH` do editor; o número não foi publicado).

## 22–23. Instalação, atualização, remoção, migração e rollback

Raiz descartável (`pacman --root /tmp/...`, dependências assumidas):

| Cenário | Resultado |
|---|---|
| instalar `advbr-websigner` 2.1.0 limpo | 42 arquivos, registro `2.1.0-1` |
| atualizar 2.0.0-4 → 2.0.1 | `upgrading`, módulos novos presentes |
| atualizar 2.0.1 → 2.1.0 | `advbr-websigner 2.1.0-1`, `components.py` e `migration.py` instalados |
| reinstalar 2.1.0 | rc=0, mesma versão |
| remover | nada sobra fora de `/var` |
| instalar os 4 pacotes de componente | todos registrados; `/opt/certisign-websigner/res/pin.glade` resolve pelo link |
| migração simulada em raiz de teste | nada escrito (teste `test_simulacao_nao_escreve`) |
| migração aplicada + rollback | arquivo e link restaurados com hash conferido |

Limitações: dependências **assumidas** (sem repositórios na raiz descartável);
scriptlets falham nessa raiz por falta de `/bin/sh` no `chroot`; sem build em
chroot limpo (`devtools`) nem em CachyOS separado. **NÃO VERIFICADO**.

## 24–25. Independência do backend legado, por componente

| Componente | Descoberta nativa | Execução nativa | Dependência residual |
|---|---|---|---|
| Softplan Web Signer | `component.json` → `bin/websigner` | `getVersion` nativo verificado na 2.0.0 | **nenhuma** |
| SafeSign | `/usr/lib/advbr/safesign/libaetpkss.so` (+ módulo p11-kit) | carga pelo p11-kit **NÃO VERIFICADA** com token nesta rodada | **nenhuma** de backend legado |
| Certisign Web Signer | `component.json` → `/usr/lib/certisign-websigner/cswebsigner` | **NÃO VERIFICADO** (UI + PIN exigem o usuário) | **nenhuma de projeto**; validação de execução pendente |

Prova estrutural: a árvore `~/.var/app` saiu de `components_dir_candidates()`
(teste `test_arvore_do_legado_fica_fora_por_padrao`) e o backend nativo devolve
`argv == [binário]` sem nenhuma menção a `legado`
(`test_backend_nativo_nao_menciona_legado`). Não é `grep` de texto: é a lista
de argumentos executada.

## 26–29. Limitações, riscos, NÃO VERIFICADO e testes manuais

Limitações conhecidas:

1. `libaetpkss.so` é binário do fornecedor: sem FULL RELRO, sem PIE. Corrigir
   exigiria recompilar — fora do escopo e proibido.
2. `pkgver=20261203` é a **data do snapshot local**, porque o fornecedor não
   expõe versão nos arquivos. Não é versão inventada; é identificador de build.
3. `component.json` do Certisign aponta para `/usr/lib/certisign-websigner/...`
   e os recursos continuam em `/opt` (caminho fixo do binário).
4. Metapacote construído com `--nodeps`.

Riscos residuais: (a) processo do mesmo UID alcança o socket (limite do
`SO_PEERCRED`, documentado); (b) operação já entregue ao hardware não é
cancelável, por desenho; (c) `advbrctl migrate --apply` mexe em `/usr`, `/etc` e
`/pkcs11` — por isso exige root explícito e tem cofre.

**NÃO VERIFICADO**: PIN, assinatura, e-SAJ, autenticação OAB; token
removido/reconectado; inicialização do Certisign com UI; carga do SafeSign pelo
p11-kit com o cartão presente; build em chroot limpo; benchmarks de latência;
scriptlets em raiz com `/bin/sh`; migração real na estação.

Testes manuais pendentes (exigem o usuário): abrir o site do assinador com o
token e ver a extensão responder após instalar os pacotes; conferir a tela de
PIN do Certisign; conferir que o Brave Origin continua sem acesso ao driver.

## 30. Comandos para o Codex

```bash
cd ~/Projects/advbr-websigner
git status --short --branch && git log --oneline --decorate -6 && git tag --list
git diff --check 5451d4e..HEAD

./scripts/run-tests.sh && ./scripts/run-tests.sh
cd tests && PYTHONPATH=../src python3 -B -m unittest integration.test_native_components -v

# fonte e pacotes (hashes acima)
./scripts/make-source-tarball.sh                     # e1ee4b3e…
cd packaging/arch/advbr-websigner && makepkg --printsrcinfo | diff .SRCINFO -
# componentes: precisa do payload local
./scripts/stage-vendor.sh
for pkg in advbr-safesign advbr-softplan advbr-certisign advbr-native; do
  ( cd packaging/arch/$pkg && BUILDDIR=/tmp/b-$pkg PKGDEST=/tmp/p-$pkg \
      makepkg -f -C ) || echo "falhou: $pkg"
done

# migração e diagnóstico (somente leitura por padrão)
advbrctl check-native; advbrctl check-packages; advbrctl check-isolation
advbrctl migrate
```

## 31. Produção preservada (reconferida no fim)

```text
pacman -Q advbr-websigner                 → advbr-websigner 2.0.0-4
pacman -Qkk advbr-websigner               → 56 entradas, 0 alteradas
systemctl is-active pcscd.socket          → active
consulta do aplicativo legado --user aplicativo legado → 1.1.5
sha256 /usr/bin/advbr-websigner           → e97e40b3…   (inalterado)
sha256 /usr/lib/advbr/safesign/libaetpkss.so → 692f18f2… (inalterado)
sha256 ~/.mozilla/…/br.com.certisign.websigner.json → 62c60c47… (inalterado)
```

Nenhum documento assinado, nenhum PIN solicitado, nenhuma unidade habilitada,
nenhum push, nenhum merge, nenhum backend legado removido, nenhum arquivo de produção
alterado.

## 32–33. Planos de migração e de reversão da estação

**Migrar** (quando o Codex aprovar): `advbrctl migrate` (simulação) →
`sudo advbrctl migrate --apply` → `sudo pacman -U` dos quatro pacotes →
`advbrctl check-native/check-packages/check-isolation` → teste manual com token
pelo usuário → só então `ADVBR_BACKEND=native` como padrão e, se tudo funcionar,
desinstalação do backend legado (decisão do usuário, fora deste escopo).

**Reverter**: `sudo pacman -R advbr-native advbr-certisign advbr-softplan
advbr-safesign` → `advbrctl migrate --rollback` (restaura arquivo e link com
hash conferido) → `ADVBR_BACKEND=legado` (ou reinstalar o 2.0.0-4) e o
`~/.local/bin/advbr-websigner.orig` continua intacto como último recurso.

## 34. Estado Git final

Branch `feat/native-arch-2.1`, `HEAD` = commit deste documento (o da 2.1.0 é
`7347d35`), tags `v2.0.1-rc.1` e `v2.1.0-rc.1`, árvore limpa, `main` intacta em
`5451d4e`, nenhum remoto atualizado.

**AGUARDANDO AUDITORIA FINAL INDEPENDENTE DO CODEX.**
