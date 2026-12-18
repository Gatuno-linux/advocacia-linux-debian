# AUDIT HANDOFF — advbr-websigner 2.0.1

Documento para a auditoria independente do **Codex**. Descreve o que foi
executado nesta árvore, com comandos, resultados e hashes reais. Onde algo não
foi verificado, está escrito **NÃO VERIFICADO** — não existe "deve funcionar".

- Data da execução: 14/12/2026
- Executor: Mistral Vibe Desktop (DeepSeek V4.1), modalidade Code Local
- Auditor final: OpenAI Codex / ChatGPT Desktop — **aprovação reservada a ele**
- Relatório auditado: `~/Documents/Codex/2026-12-14/q-2/outputs/Auditoria-AdvBr.md`

---

## 1. Estado inicial (conferido, não presumido)

| Item | Valor observado |
|---|---|
| Branch / HEAD | `main` / `5451d4eba98f2d30267bdf92d0675b3f4f47184b` (tag `v2.0.0-4`) |
| Árvore Git | limpa antes do primeiro commit desta etapa |
| Pacote instalado | `advbr-websigner 2.0.0-4` |
| `pacman -Qkk advbr-websigner` | 56 entradas, 0 alteradas |
| Fonte 2.0.0-4 (`sha256sum`) | `06e5b48c0829c7b59642e219f497248c5cc1fe479219058aa7ac1d86883943d1` |
| `libaetpkss.so` (três cópias) | `692f18f2fc2299907ecebafaa6bcc28d6b5a63be21df966459ab2d6d8662431e` |
| `/usr/bin/advbr-websigner` | `e97e40b342ce24cab9a52750f62cea04505c22d16e8ca7961ac51a0b904d43b8` |
| `/usr/bin/advbrctl` | `7624a6a54b615b006eb40071645a49e6e0417654be714f9c7eb8a48949ed13ad` |
| `~/.local/bin/advbr-websigner.orig` | `e0c01889f98d5c9ecc2f716a4b905159affcc8d9c2ec20822d2b803420e6f7d0` |
| `/usr/lib/mozilla/native-messaging-hosts/br.com.softplan.webpki.json` | `758f55460950c1f4c15add1d885e499836a5a5f8deab7e42ecb477b06100f19f` |
| `~/.mozilla/native-messaging-hosts/br.com.certisign.websigner.json` | `62c60c476ae371716b0355dbf7209b6d8e22c4424859a430ed46e12bd266f952` |
| `/etc/pkcs11/modules/advbr-safesign.module` | `bfa4d71ba3db07e695c8d27d28d20bc6b3188083c2ae98414bcf42e962e5e500` |
| `~/.config/pkcs11/modules/advbr-opensc-pkcs11.module` | `2a301dc8731e741ebbd086c0061de573535d8af8ca66895d45140ce3f816476d` |
| `pcscd.socket` | `active` |
| Firefox | `162.0-1` |
| backend legado `aplicativo legado` | `1.1.5`, modo usuário |
| Token | `Bus 010 Device 006: ID 1059:0017 Giesecke & Devrient StarSign CUT` |
| Trava cooperativa | `/tmp/ai-agents-sys.lock` ausente; nenhum `pacman|paru|snapper` rodando |

Snapshot dessa lista: `/tmp/advbr-production-baseline.txt`, reconferido no fim
(§12). **Nada de produção foi alterado nesta etapa.**

## 2. Commits e tags

| Papel | Referência |
|---|---|
| Commit inicial (referência da auditoria) | `5451d4eba98f2d30267bdf92d0675b3f4f47184b` (`v2.0.0-4`) |
| Branch de desenvolvimento | `feat/native-arch-2.1` (criada de `v2.0.0-4`) |
| Commit 1 — correções A1–A5, M1–M5, B1 | `8e76072` (37 arquivos, +2756 / −309) |
| Commit 2 — achado D1 (reserva de display) + 4 testes | `b3f40b1` |
| Commit 3 — `sha256sums` da fonte + este documento | hash em `dist/CHECKSUMS-2.0.1.txt` (fora do Git) |
| Tag local de candidato | `v2.0.1-rc.1` |
| `main` | **intocada**; nenhum push, nenhum merge |

Sem referência circular de hash: o tarball de fonte é determinístico e
**exclui** `packaging/` e `docs/AUDIT_HANDOFF*.md`, então corrigir o `PKGBUILD`
ou este documento **não** muda o sha256 da fonte. Por isso o commit 3 pode
registrar o hash do tarball sem invalidá-lo.

## 3. Arquivos criados e modificados

Criados:

- `src/advbr_websigner/lifecycle.py` — ticket de requisição, estados, prazo
  absoluto, cancelamento, `peer_closed`, `process_start_time`.
- `src/advbr_websigner/pkcs11.py` — resolução de módulos p11-kit, precedência,
  identidade de biblioteca, isolamento do Brave.
- `tests/regression/test_audit_remediation.py` — 45 testes, um por item
  (41 da auditoria + 4 do achado D1).
- `docs/audit-remediation.md` — matriz A1–A5, M1–M5, B1 + D1.
- `CHANGELOG.md` do projeto.

Modificados: `src/advbr_websigner/{daemon,channel,client,cli,backend,ctl,protocol,paths,security,display,__init__}.py`,
`reapply.sh`, `scripts/make-source-tarball.sh`, `tests/support.py`,
`tests/fixtures/fake_signer.py`, `tests/unit/{test_client,test_daemon}.py`,
`tests/integration/{test_daemon_process,test_end_to_end}.py`,
`packaging/arch/advbr-websigner/{PKGBUILD,.SRCINFO}`, `README.md`, `AGENTS.md`,
`SECURITY.md`, `docs/{architecture,configuration,security,tests,troubleshooting,rollback,installation}.md`,
`docs/AUDIT_HANDOFF.md` (banner de documento histórico).

Nenhum arquivo de produção, manifesto ativo, módulo PKCS#11, configuração do
Umbriel, do Brave ou do backend legado foi tocado.

## 4. Arquitetura resultante

```text
Firefox ──stdio (4 bytes LE + JSON)──> host NM
                                        │ AF_UNIX 0600
                                        ▼
                            daemon (um por componente)
                              ├── RequestTicket (lifecycle.py) → fila com prazo
                              ├── request_lock                → 1 entrega por vez
                              ├── backend nativo | legado     → escolha explícita
                              ├── Xwayland :70–:79 + xauth     → UI do componente
                              └── mini-WM (Xlib)               → foco/ocultar
advbrctl ──AF_UNIX 0600 (ctl.sock)──────┘  canal administrativo separado
```

Decisões que mudaram o desenho:

1. **Dois sockets** (M3): o host de Native Messaging é alcançável por conteúdo
   web; o `ctl.sock` não. O canal do navegador recusa `advbr_ctl`.
2. **Entrega é irreversível**: `ENTREGA_INICIADA` não volta atrás — cancelar
   depois do primeiro byte arriscaria assinatura dupla.
3. **Prazo desde a fila, não desde a trava** (A1): era a origem do pedido tardio.
4. **Ambiente do filho em lista de permissão** (M4), em vez de herdar e filtrar.
5. **Posse do display provada pelo PID do lock** (D1), não pela existência do
   socket.

## 5. Itens da auditoria

Detalhe completo (evidência, reprodução, causa, correção, teste, limitações) em
`docs/audit-remediation.md`. Resumo:

| ID | Causa raiz confirmada | Correção | Teste | Estado |
|---|---|---|---|---|
| A1 | executava sem reavaliar parada/expiração depois da trava | `lifecycle.py`: ticket + 3 portões antes **e** depois da trava | `QueueLifecycleTests` | CORRIGIDO |
| A2 | `os.write` bloqueante; `poll()` como prova de morte; `FramingError` escapando | escrita com `select`+prazo, drenagem antes de concluir morte, erro contido | `CommunicationTests` | CORRIGIDO |
| A3 | pedido novo descartado quando havia sincronização viva | alvo único + último estado + geração de sessão | `WindowSyncTests` | CORRIGIDO |
| A4 | comando backend legado único para os dois fornecedores; queda silenciosa no nativo | comando por fornecedor; erro explícito | `test_backend_*` | CORRIGIDO/PARCIAL (nativo = 2.1.0) |
| A5 | SafeSign sem dono pacman; rollback olhava só o wrapper | `reapply.sh` confere manifesto efetivo; pacote na 2.1.0 | `InstallerTests` | CORRIGIDO/PARCIAL |
| M1 | `shutdown(SHUT_RDWR)` no socket herdado do systemd | `close_listening(owned=…)` + `select`/`WakePipe` | `SystemdSocketTests` | CORRIGIDO |
| M2 | duplicidade por nome de arquivo; Brave por substring; libs da cópia backend legado | `pkcs11.py` por inode/`remote`/precedência | `DiagnosticsTests` | CORRIGIDO |
| M3 | canal único; credencial ausente aceita | `ctl.sock`; falha fechada; componente validado | `ChannelSeparationTests` | CORRIGIDO |
| M4 | `display_env` reinjetava variável; libs de todos os componentes; stderr cru | lista de permissão; stderr sanitizado; sem root | `test_ambiente_*` | CORRIGIDO |
| M5 | dry-run escrevia; argumentos do Firefox descartados | dry-run/check só leitura; `filter_browser_arguments` | `InstallerTests`, `ArgumentTests` | CORRIGIDO |
| B1 | órfão por cmdline; tarball sem `tests/` | `PidTracker` por `starttime`; suíte no `check()` | `OrphanTrackingTests` | CORRIGIDO |
| **D1** | display entregue a dois processos; socket alheio aceito como próprio | `claim_display()` com `flock`; `lock_pid()` como prova de posse | `DisplayClaimTests` | CORRIGIDO |

**D1 é achado meu, não do relatório** — encontrado porque a validação de
concorrência falhou de verdade (`FAILED (failures=1)` em duas suítes
simultâneas). Preservar o registro importa: a suíte "verde" da 2.0.0 escondia
isso, e o Codex não tinha como ver.

## 6. Testes — resultados reais

```text
./scripts/run-tests.sh
Ran 205 tests in 25.483s   OK
Ran 205 tests in 24.518s   OK
Ran 205 tests in 25.580s   OK

# duas suítes simultâneas (o cenário que falhava em D1)
Ran 205 tests in 25.466s   OK
Ran 205 tests in 25.026s   OK
```

Distribuição por arquivo:

| Arquivo | Testes |
|---|---|
| `unit/test_framing.py` | 18 |
| `unit/test_protocol.py` | 16 |
| `unit/test_security.py` | 18 |
| `unit/test_display.py` | 15 |
| `unit/test_channel.py` | 12 |
| `unit/test_compositor.py` | 20 |
| `unit/test_client.py` | 12 |
| `unit/test_daemon.py` | 25 |
| `integration/test_daemon_process.py` | 8 |
| `integration/test_end_to_end.py` | 10 |
| `integration/test_xwayland_live.py` | 6 |
| `regression/test_audit_remediation.py` | 45 |
| **total** | **205** |

- Executados **205**; aprovados **205**; falhas **0**; ignorados **0**.
- Nenhum teste foi reduzido, renomeado para "pular" ou desativado.
- A suíte roda com `-W error::ResourceWarning`: descritor vazado é falha.
- Histórico honesto: a primeira rodada concorrente **falhou** (1 teste). A
  falha virou o item D1, foi corrigida e coberta por 4 testes.

## 7. Empacotamento — resultados reais

Fonte determinística (`git archive` de `b3f40b1`):

```text
./scripts/make-source-tarball.sh
dist/advbr-websigner-2.0.1.tar.zst   133492 bytes
sha256  c1b72307577ee33df9c133f82ce6784a3c2f87f17a9e94ae8fcd31ef6316fe40
```

Build em `/tmp/advbr-b201b` (usuário comum, nunca root):

```text
makepkg --printsrcinfo | diff - .SRCINFO   → idênticos
makepkg --cleanbuild --clean -f            → rc=0
  check(): Ran 205 tests in 25.016s / OK
  ==> Finished making: advbr-websigner 2.0.1-1
advbr-websigner-2.0.1-1-any.pkg.tar.zst   105933 bytes
sha256  307ee523b0b3ab1833d77c7194776dae3d7c71fda4cabccc2a041ae6540e965b
```

```text
namcap PKGBUILD  → sem saída (limpo)
namcap <pacote>  → advbr-websigner W: Dependency included, but may not be
                   needed ('xorg-xwayland')
```

O aviso é conhecido e **aceito de propósito**: o pacote é `any` (só
Python/JSON/shell), então `namcap` não vê uso de Xwayland no binário — mas o
daemon o executa em tempo de execução para os componentes proprietários.
`xorg-xwayland` continua em `depends`.

Conteúdo: **58 entradas** (42 arquivos + 16 diretórios), tamanho instalado
`308.81 KiB`. Nenhum caminho pessoal absoluto, nenhum `.pyc`, nenhum binário
proprietário, nenhum `.var/app`. Permissões: `755` em `usr/bin/*`, `644` nos
demais.

Testes de instalação em **raiz descartável** (`pacman --root /tmp/advbr-root201c`,
`--assume-installed python --assume-installed xorg-xwayland`):

| Operação | Resultado observado |
|---|---|
| instalação limpa 2.0.0-4 (reconstrução) | registro `advbr-websigner 2.0.0-4` |
| atualização 2.0.0-4 → 2.0.1-1 | `upgrading advbr-websigner...`; `lifecycle.py` e `pkcs11.py` presentes |
| reinstalação 2.0.1-1 | rc=0, mesma versão |
| remoção | `package 'advbr-websigner' was not found` depois; 0 arquivos restantes fora de `/var` |
| diff de listas de arquivos 2.0.0-4 → 2.0.1 | **só adições** (2 módulos, 1 documento) |

Limitações honestas destes testes:

- Dependências **assumidas**: a raiz descartável não tem repositórios
  sincronizados, então o grafo `python`/`xorg-xwayland` não foi exercitado.
- Os *scriptlets* (`.install`, apenas mensagens) falham nessa raiz com
  `call to execv failed`, porque a raiz vazia não tem `/bin/sh` para o `chroot`
  que o pacman faz. **NÃO VERIFICADO** em chroot real.
- Sem build em chroot Arch limpo (`devtools`) nem em CachyOS separado.
  **NÃO VERIFICADO**.
- O pacote 2.0.0-4 usado no teste de atualização é **reconstrução** do tag
  `v2.0.0-4` com o `tar` determinístico atual; o sha256 da fonte dessa
  reconstrução (`070e3d66…`) difere do registrado no `PKGBUILD` original
  (`06e5b48c…`), porque o script antigo não usava as mesmas opções de `tar`.
  Serve para provar o caminho de atualização, não é o binário publicado.

## 8. Dependências

Runtime do pacote: `python` (3.11+; aqui 3.14.10), `xorg-xwayland`.
Opcionais: `p11-kit`, `ccid`, `pcsclite`, `xorg-xauth`, `umbriel`, `legado`.
Nenhuma dependência Python de terceiros: só stdlib.

## 9. Componentes proprietários

| Componente | Origem | Situação nesta etapa |
|---|---|---|
| SafeSign `libaetpkss.so` | instalador oficial GD/AdvBr | três cópias idênticas no host, **fora do pacman** (A5; pacote na 2.1.0) |
| Softplan Web Signer 2.15.0 | AdvBr | caminho nativo já verificado em etapa anterior; sem alteração aqui |
| Certisign Web Signer | AdvBr | continua **backend legado** (A4 parcial) |

Nenhum binário proprietário entrou no Git (`*.so` e `components/` ignorados).

## 10. Independência do backend legado nesta versão

- Softplan/SafeSign: o caminho nativo existente continua válido; a 2.0.1 não
  introduz dependência nova de backend legado.
- Certisign: **ainda depende** de
  `execução legada --command=adv-br-assinador … certisign`. É dependência do
  componente, não do projeto; a 2.1.0 trata isso ou declara o bloqueio.
- `legado` permanece `optdepends` (rollback), nunca `depends`.

## 11. Riscos residuais e o que **não** foi verificado

Riscos:

1. `SO_PEERCRED` iguala processos do mesmo UID: sem MAC (SELinux/AppArmor) não
   existe isolamento entre processos do mesmo usuário. Documentado, não resolvido.
2. Certisign nativo ainda não validado (depende do fornecedor).
3. Operação já entregue ao hardware não é cancelável — por desenho, para não
   assinar duas vezes.
4. O daemon mantém o processo do fabricante vivo durante a sessão: é o que dá
   PIN único e é o que mantém memória ocupada.

**NÃO VERIFICADO** (declarado, não maquiado):

- PIN, assinatura real, login e-SAJ e autenticação OAB — proibidos nesta etapa.
- Token físico removido/reconectado, suspensão do sistema.
- `doctor` contra instalação **totalmente** nativa (não existe ainda).
- Build em chroot limpo (`devtools`) e validação em CachyOS separado.
- Scriptlets do pacote em raiz com `/bin/sh`.
- Benchmarks comparativos 2.0.0-4 × 2.0.1 × 2.1.0 (Passo 17 → entrega 2.1.0).

## 12. Preservação da produção (reconferida no fim)

```text
pacman -Q advbr-websigner                     → advbr-websigner 2.0.0-4
pacman -Qkk advbr-websigner                   → 56 entradas, 0 alteradas
systemctl is-active pcscd.socket              → active
consulta do aplicativo legado --user aplicativo legado     → 1.1.5
lsusb -d 1059:0017                            → StarSign CUT presente
sha256 /usr/bin/advbr-websigner               → e97e40b3…  (inalterado)
sha256 /usr/lib/advbr/safesign/libaetpkss.so  → 692f18f2…  (inalterado)
sha256 ~/.mozilla/…/br.com.certisign.websigner.json → 62c60c47… (inalterado)
```

Nenhum documento assinado, nenhum PIN solicitado, nenhuma unidade de produção
habilitada, nenhum push, nenhum merge na `main`, nenhum backend legado removido.

## 13. Comandos exatos para o Codex

```bash
# 1. estado e histórico
cd ~/Projects/advbr-websigner
git status --short --branch
git log --oneline --decorate -6
git tag --list 'v2.0.1*'
git diff --check 5451d4e..HEAD

# 2. testes: 3 rodadas + 2 concorrentes (todas 205/OK)
./scripts/run-tests.sh && ./scripts/run-tests.sh && ./scripts/run-tests.sh
( ./scripts/run-tests.sh >/tmp/cc1.log 2>&1 & ./scripts/run-tests.sh >/tmp/cc2.log 2>&1 & wait )
grep -hE 'Ran|^OK|FAILED' /tmp/cc1.log /tmp/cc2.log

# 3. fonte e pacote (hash da fonte deve ser c1b72307…)
./scripts/make-source-tarball.sh
cd packaging/arch/advbr-websigner
makepkg --printsrcinfo | diff .SRCINFO -
cp ../../../dist/advbr-websigner-2.0.1.tar.zst . && makepkg --cleanbuild --clean -f
namcap PKGBUILD && namcap advbr-websigner-2.0.1-1-any.pkg.tar.zst
pacman -Qip advbr-websigner-2.0.1-1-any.pkg.tar.zst
pacman -Qlp advbr-websigner-2.0.1-1-any.pkg.tar.zst | wc -l   # 58

# 4. os itens da auditoria, um por um
cd ../../tests
for t in QueueLifecycleTests CommunicationTests WindowSyncTests \
    ChannelSeparationTests SystemdSocketTests DiagnosticsTests InstallerTests \
    ArgumentTests OrphanTrackingTests DisplayClaimTests; do
    PYTHONPATH=../src python3 -B -m unittest "regression.test_audit_remediation.$t" -v || break
done

# 5. produção intacta
pacman -Q advbr-websigner && systemctl is-active pcscd.socket && \
  consulta do aplicativo legado --user aplicativo legado | head -3
```

## 14. Leitura recomendada, nesta ordem

1. `docs/audit-remediation.md` — o que cada item exigia, causa e correção.
2. `docs/architecture.md` §7 e §8 — fila e dois canais.
3. `src/advbr_websigner/lifecycle.py` — o mecanismo que sustenta A1.
4. `src/advbr_websigner/display.py` (`claim_display`, `lock_pid`) — D1.
5. `tests/regression/test_audit_remediation.py` — a prova executável.
6. `docs/security.md` §8 e `SECURITY.md` §6 — o que mudou de fronteira.

**AGUARDANDO AUDITORIA FINAL INDEPENDENTE DO CODEX.**
