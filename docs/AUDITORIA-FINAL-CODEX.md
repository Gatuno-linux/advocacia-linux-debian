# AUDITORIA FINAL — AdvBr WebSigner 2.1.0 (candidato `v2.1.0-rc.3`)

Data: 14/12/2026 · Executor: OpenCode (DeepSeek V4.1 Flash) · Auditor final:
Codex — **a recomendação de promoção estável permanece exclusivamente com o
Codex**. Este documento não substitui auditoria independente.

## 1. Commits, branches e tags

### Linha 2.1.0 (`feat/native-arch-2.1`)

- Referência inicial desta finalização: `f127ee523324783dccc9666ceb72ef54a74a5024`
  (`v2.1.0-rc.2`).
- Base histórica preservada: `5451d4eba98f2d30267bdf92d0675b3f4f47184b`
  (`main`, `v2.0.0-4`, `feat/native-arch`).
- Commits locais desta etapa (ordem cronológica):
  1. `a61d694` — `fix(packaging): publica link SONAME libaetpkss.so.3 no advbr-safesign`
  2. `35ef9fa` — `fix(rollback): valida conjuntos aprovados e atualiza SafeSign por pkgrel`
  3. `729f4d7` — `fix(client): recusa credenciais de par indisponíveis no cliente`
  4. `167ca01` — `fix(diagnostics): valida SONAME, links, perfis Firefox e módulos p11-kit`
  5. `99fed00` — `docs: registra finalização 2.1.0, SONAME, diagnósticos e rollback`
  6. `c1c063d` — `build(arch): revisa host 210-3 e metapacote com SafeSign SONAME 3`
  7. `3eac9d2` — `docs: preserva NOTICE e componentes inalterados; detalha Certisign em doc próprio`
  8. `27b76ec` — `build(arch): atualiza hash da fonte 210 com documentação final`
  9. Commit final de documentação (este arquivo + `HOMOLOGACAO-2.1.0.md`), pai
     `27b76ec`; hash final = `git rev-parse v2.1.0-rc.3` (tag local criada
     após este commit, sem push).
- Tag nova local: `v2.1.0-rc.3`. Tags anteriores preservadas sem alteração:
  `v2.0.0`, `v2.0.0-3`, `v2.0.0-4`, `v2.0.1-rc.1`, `v2.0.1-rc.2`,
  `v2.1.0-rc.1`, `v2.1.0-rc.2`, `entrega-2.0.0-auditoria`.
- Push/release: não executados. `main` intocada.

### Linha 2.0.1 (`fix/2.0.1-rc2`)

- Referência inicial: `9484d7edf5944ee5380ac8a49320430ec8a13c7a` (`v2.0.1-rc.2`).
- Commits locais:
  1. `1112ae7` — `fix(client): recusa credenciais de par indisponíveis na linha 2.0.1`
  2. `22b8074` — `build(arch): revisa candidato 2.0.1-3`
  3. `964e808` — `chore: ignora payload local vendor no checkout 2.0.1`
- Commit final: `964e808`; tag local nova `v2.0.1-rc.3` (sem push).
- Correção incorporada: apenas a recusa de credencial de par indisponível
  (`SO_PEERCRED` retornando `uid == -1`) no cliente — compatível com o escopo
  2.0.1. Não foram trazidos componentes nativos, migração do SafeSign nem
  diagnósticos exclusivos da 2.1.0. Pacote `advbr-websigner 2.0.1-3`.

## 2. Alterações realizadas nesta etapa (2.1.0)

- **`packaging/arch/advbr-safesign/{PKGBUILD,.SRCINFO}`**: `pkgrel=3`,
  instalação de `/usr/lib/libaetpkss.so.3 -> advbr/safesign/libaetpkss.so` com
  `test -ef` de mesmo inode. A alteração estava no working tree recebido do
  Codex e foi revisada, commitada e preservada.
- **`src/advbr_websigner/package_sets.py`** (novo) e
  **`scripts/verify-package-set.py`** (novo): manifesto JSON de conjuntos
  aprovados, validação de hash SHA-256, metadados `pacman -Qip`/`-Qi`,
  integridade `pacman -Qkk`, aceitação de conjuntos aprovados e subconjuntos
  consistentes, recusa de versões arbitrárias/misturas/links simbólicos/planos
  com travessia de caminho. Sem caminho pessoal no código.
- **`dist/rc3/approved-sets.json`** (fora do Git, artefato local): conjuntos
  `rc2-2.1.0-2`, `rc2-2.1.0-2-safesign3`, `rc3-2.1.0-3` e `rollback_host`
  `2.0.0-4`, com artefatos antigos e novos preservados em
  `dist/rc3/packages/historico/`.
- **Roteiro local `advbr-rc2.py`** (fora do Git, material do Codex): cópia
  original preservada em `advbr-rc2.py.orig` (SHA-256
  `78f5124413366007cadeb8e1fc6cec5b1f6f3645fe8b2cd0e94c2f41cb29c8d1`);
  atualizado para carregar `dist/rc3/approved-sets.json`, aceitar o conjunto
  `rc3-2.1.0-3`, validar hash/metadados/integridade e manter cofre explícito,
  recusa de conflitos e retorno a `2.0.0-4`.
- **`src/advbr_websigner/firefox.py`** (novo): resolução de manifestos
  instalados × efetivos com precedência e deduplicação de `/usr/lib64` (link
  para `/usr/lib`), leitura de `profiles.ini`/`extensions.json` (somente IDs das
  extensões WebSigner, sem dados pessoais).
- **`src/advbr_websigner/ctl.py`**:
  - `elf_soname` e `safesign_checks`: biblioteca principal, SONAME
    `libaetpkss.so.3`, dependências ELF, existência/quebra/destino dos três
    links;
  - `cmd_check_native`: binários do host, `component.json`, 8 recursos do
    Certisign, ELF dos componentes, backend nativo, separação
    instalado/backend de integração funcional não verificada;
  - `cmd_check_browser`: manifesto instalado × efetivo × manifesto sombreado,
    extensão compatível ativa/desativada/ausente/desconhecida;
  - `cmd_check_pkcs11`/`cmd_check_isolation`: isolamento Brave declarado como
    configuração e aviso separado de isolamento efetivo não observado;
    duplicidade por identidade real (dev/inode) distinguindo links de módulos;
  - `cmd_check_packages`: consulta `pacman` inconclusiva distinguida de ausente,
    posse de `/usr/lib/libaetpkss.so.3`.
- **`src/advbr_websigner/client.py`**: `uid == -1` do `SO_PEERCRED` também é
  recusado no cliente (falha fechada nos dois sentidos). A mesma correção
  compatível foi aplicada na linha 2.0.1.
- **Testes novos**: `tests/unit/test_package_sets.py` (16),
  `tests/regression/test_diagnostics_final.py` (16) e regressão de credencial
  em `tests/unit/test_client.py` (1). Total 2.1.0: **276**. Total 2.0.1: **214**.
- **Documentação**: `README.md`, `AGENTS.md`, `CHANGELOG.md`, `NOTICE`,
  `SECURITY.md`, `docs/{AUDIT_HANDOFF,architecture,components,configuration,
  installation,migration,rollback,tests,troubleshooting}.md`, novo
  `docs/certisign-safesign.md`, novo `docs/HOMOLOGACAO-2.1.0.md`, novo
  `docs/AUDITORIA-FINAL-CODEX.md`. `NOTICE` e `docs/components.md` foram
  mantidos byte a byte iguais aos originais para não alterar o conteúdo de
  pacotes de componente inalterados.
- **`scripts/make-source-tarball.sh`**: exclui os dois novos documentos de
  auditoria/homologação do tarball determinístico, evitando loop de hash.
- **Nenhuma alteração no caminho quente** de `daemon.py`, `channel.py`,
  `lifecycle.py`, `display.py`, `compositor.py`, `xwm.py`, `backend.py` ou
  `protocol.py` nesta etapa; nenhuma otimização especulativa foi feita.

## 3. Achados A1–A5, M1–M5, B1, D1

Detalhe histórico completo em `docs/audit-remediation.md` (2.0.0-4→2.0.1) e
`docs/AUDIT_HANDOFF_2.1.0.md` (2.1.0-rc.1). Revisão desta etapa:

| ID | Situação revisitada | Evidência/teste nesta árvore |
|---|---|---|
| A1 | Fila com `RequestTicket`; revalidação após `_ensure_ui` e antes do primeiro byte; operação entregue nunca repetida | `QueueLifecycleTests`, `test_before_first_write`, suíte 276 OK |
| A2 | Escrita não bloqueante com prazo; PARTIAL sem leitura; limite de resposta pelo cabeçalho; JSON com chave duplicada recusado; canal dessincronizado descartado | `CommunicationTests`, `test_no_read_after_partial`, `test_duplicate_key`, `test_response_cap_before_body` |
| A3 | Último estado de janela prevalece; geração de sessão revalidada após consulta ao compositor | `WindowSyncTests`, `test_session_changes_during_query`; uso `window-minimize` no Umbriel preservado |
| A4 | Certisign nativo empacotado, manifesto de sistema e lançador direto; backend nativo não consulta backend legado; execução nativa homologada pelo usuário e técnico | `NativeManifest*`, `choose_backend`, `check-browser`/`check-native`; `HOMOLOGACAO-2.1.0.md` |
| A5 | SafeSign sob pacman, migração com cofre/journal durável e rollback que recusa conflito/alteração posterior; revisão `20261203-3` aceita por conjuntos aprovados | `test_migration_rc2.py` (10), `test_package_sets.py` (16), ciclo em overlay |
| M1 | Socket herdado do systemd: `close_listening(owned=…)`, `WakePipe`; duas ativações testadas por Codex no RC2; sintaxe validada de novo | `SystemdSocketTests`, `systemd-analyze --user verify` OK |
| M2 | Diagnóstico sem falsa garantia; novos checks de SONAME/links/extensões/manifesto sombreado/isolamento config×observado; ausência opcional não vira sucesso | `test_diagnostics_final.py` (16), saída real `advbrctl` |
| M3 | Canais separados; `advbr_ctl` recusado no navegador; ambiguidade erro; `SO_PEERCRED` falha fechada nos dois lados; componente validado antes de caminho | `ChannelSeparationTests`, teste novo no cliente; `check` 276 OK |
| M4 | Ambiente do filho em lista de permissão; `LD_LIBRARY_PATH` só do componente; stderr de terceiro apenas contagem de bytes; daemon recusa root | `test_ambiente_do_filho_*`, `test_libs_de_apoio_*`, revisão de `backend.py` |
| M5 | `reapply.sh --dry-run/--check` somente leitura; staging/troca; argumentos do Firefox filtrados; rollback local reporta alvo efetivo | `InstallerTests`, `ArgumentTests`, `reapply.sh` inalterado |
| B1 | Pipes de teste fechados sem `ResourceWarning`; `tests/` no tarball; `check()` do PKGBUILD executa suíte inteira; órfão por PID+starttime | Duas rodadas 276 sem ResourceWarning; `check()` do makepkg 276 OK; `OrphanTrackingTests` |
| D1 | Reserva de display por `flock` + PID do lock; recursos de terceiro não removidos no `stop()` | `DisplayClaimTests`, `test_foreign_x_resources` |

## 4. Testes e validação executados

```text
./scripts/run-tests.sh -v (2.1.0)  → Ran 276 tests in 23.074s  OK (skipped=6)
./scripts/run-tests.sh -v (2.1.0)  → Ran 276 tests in 23.192s  OK (skipped=6)
check() do makepkg (2.1.0-3)       → Ran 276 tests in 23.136s  OK (skipped=6)
./scripts/run-tests.sh -v (2.0.1)  → Ran 214 tests in 22.682s  OK (skipped=6)
check() do makepkg (2.0.1-3)       → Ran 214 tests in 22.715s  OK (skipped=6)
```

Sem `ResourceWarning` nas rodadas. `compileall`, `bash -n`,
`shellcheck reapply.sh scripts/*.sh`, `systemd-analyze --user verify`,
`git diff --check` e `makepkg --printsrcinfo` (5 receitas) retornaram sem erro.
Logs preservados em `dist/rc3/validation/` (`test-run1.log`, `test-run2.log`,
`cycle-overlay.log`, `namcap-*.txt`, `pdfsig.txt`) e
`dist/201-rc3/` (`test-201-run1.log`, `namcap-201-rc3.txt`).

Os 6 testes pulados são os de Xwayland real quando o ambiente de sessão não
oferece display; permanecem como `skipped`, não como aprovados.

## 5. Pacotes, fontes e SHA-256

### Instalados na estação (confirmados por `pacman -Q` e `pacman -Qkk`)

```text
advbr-websigner 2.1.0-3   65 arquivos, 0 alterados
advbr-safesign  20261203-3 17 arquivos, 0 alterados
advbr-softplan  20261203-2 15 arquivos, 0 alterados
advbr-certisign 20261203-2 28 arquivos, 0 alterados
advbr-native    1-3        5 arquivos, 0 alterados
```

Transição comprovada: `vercmp 2.1.0-3 2.1.0-2` = 1,
`vercmp 20261203-3 20261203-2` = 1, `vercmp 1-3 1-2` = 1 e
`pacman -T ...` = 0 para o metapacote.

### Artefatos canônicos em `dist/rc3/`

```text
3bcd5031e666b03c486118d1973ddd50cc5f0fae93323a222a9b127913a2ee14  advbr-websigner-2.1.0.tar.zst
dc55aa155d03bbc553933153ed39d77f65ee88fd84fe5cc2f39d416d58f3265b  approved-sets.json
34c61a41a08ba6912a03b707c36f48569aa288b4051cf15f643e574b3f4e38a9  packages/advbr-websigner-2.1.0-3-any.pkg.tar.zst
46f1d91de8d2948f872d2e0cc3fd976ccbe87980f84000b93e03137dab0fd52e  packages/advbr-safesign-20261203-3-x86_64.pkg.tar.zst
e9b925631693e344ce3084597f98f7bc34bbfef9313fe92388baa102ba9f9599  packages/advbr-softplan-20261203-2-x86_64.pkg.tar.zst
066a4a02c70d41011c1e3f41d021736309ec7a6937c80a07be053288b7f65e11  packages/advbr-certisign-20261203-2-x86_64.pkg.tar.zst
e85d8022f63201bd060614175436c1890ee4d1b9c4c871cf746e0f5fb1cfc9d5  packages/advbr-native-1-3-any.pkg.tar.zst
```

Histórico em `dist/rc3/packages/historico/`: host 2.0.0-4
`03c1765b…`, host 2.1.0-2 `64e4677d…`, SafeSign 2 `5371cde9…`, Softplan 2
`e9b92563…`, Certisign 2 `066a4a02…`, metapacote 1-2 `a07a4bcd…`.

Linha 2.0.1 em `dist/201-rc3/`: fonte
`63ae1bd26093ab9f5d7630f14961239f825612ac88dfe6a830aa097b0d50610f`,
pacote `advbr-websigner-2.0.1-3-any.pkg.tar.zst`
`6348af8ceb6db6521037995355134440f644a9d1db5cad0788150de6f7bf955b`.

### Construção e reprodutibilidade

- As cinco receitas 2.1.0 foram preparadas via `scripts/prepare-arch.py` em
  `/tmp/opencode/advbr-final/recipes` a partir de `vendor/` local e do tarball
  de fonte do commit; `makepkg --printsrcinfo` igual aos `.SRCINFO`;
  `makepkg --verifysource` e `makepkg --cleanbuild --clean` executados sem
  `--nodeps` e sem caminhos pessoais nas receitas.
- Host `2.1.0-3` e metapacote `1-3` foram reconstruídos em diretório limpo
  (`/tmp/opencode/…`) e são os artefatos canônicos novos.
- SafeSign `20261203-3`, Softplan `20261203-2` e Certisign `20261203-2`:
  reconstruídos em `/tmp/opencode/…`; os arquivos instalados (caminhos e
  SHA-256 de conteúdo) são **idênticos** aos artefatos canônicos aprovados
  (`same_paths=True`, `same_content=True`), e o `.BUILDINFO` do SafeSign
  confirma `pkgbuild_sha256sum = bc52e8f6…`, igual ao PKGBUILD versionado.
  Os artefatos canônicos anteriores foram preservados para não reutilizar a
  mesma versão com arquivo diferente; eles carregam metadados `.BUILDINFO` da
  construção de homologação do Codex (fora do payload instalado). Nenhum
  caminho pessoal existe nas receitas versionadas.
- Detalhe: `packaging/arch/advbr-safesign/libaetpkss.so` e outros payloads
  proprietários continuam fora do Git; `git status` não os inclui.

## 6. Evidências do SONAME e do Certisign

```text
readelf -d /usr/lib/advbr/safesign/libaetpkss.so | grep SONAME
  SONAME: libaetpkss.so.3
pacman -Qo /usr/lib/libaetpkss.so /usr/lib/libaetpkss.so.3 /pkcs11/adv-br.so
  todos advbr-safesign 20261203-3
readlink -f dos três = /usr/lib/advbr/safesign/libaetpkss.so
ctypes.CDLL("libaetpkss.so") e ctypes.CDLL("libaetpkss.so.3"): mesmo handle
C_Initialize=0, C_GetSlotList(tokenPresent=True)=0 count=1, C_Finalize=0
```

A extensão Certisign WebSigner 2.17.7 está ativa no perfil `default-release`
(`websigner@certisign.com.br`). A opção personalizada já comprovada pelo usuário
não foi alterada; o link SONAME agora permite a opção padrão “Dispositivos
SafeSign AET”. Não foi habilitada nenhuma configuração duplicada. A validação
física do Portal OAB após esta revisão permanece pendente do usuário
(`HOMOLOGACAO-2.1.0.md`).

## 7. Homologação

Ver tabela completa, datas e limitações em
[`HOMOLOGACAO-2.1.0.md`](HOMOLOGACAO-2.1.0.md). Resumo:

- **Aprovado pelo usuário (histórico, antes da atualização do SafeSign):**
  login/PIN e-SAJ, ocultação Xwayland, Gov.br, reconhecimento Certisign,
  Portal OAB após ajuste pessoal, assinatura de teste.
- **Observado tecnicamente nesta etapa:** SONAME/links/ctypes, 1 token presente,
  diagnósticos, Softplan nativo `getVersion` (313,3 ms; 236,4 ms; 231,1 ms),
  lançador Certisign nativo inicia/encerra rc=0 sem comandos, extensões ativas,
  manifestos efetivos, backend legado preservado, cofre íntegro, 13 processos Brave
  Origin sem `libaetpkss`/`adv-br.so`/`opensc` mapeados.
- **Não realizado:** certificado duplicado no Firefox, novo Portal OAB pós-
  atualização, validação criptográfica do PDF (arquivo fornecido sem assinatura
  incorporada — `pdfsig`: “does not contain any signatures”), cancelamento
  físico, remoção/reinserção do token, suspensão/retomada, fechamento real do
  Firefox → daemon.

## 8. Desempenho

O caminho quente não foi alterado nesta etapa. Medição atual do wrapper/daemon
com assinador sintético em runtime temporário (`/tmp/opencode`):
partida fria mediana **92,9 ms** (n=3), `getVersion` aquecido mediana **23,0 ms**
(n=10), ocioso **0,0% CPU / 24,1 MiB RSS / 3 threads / 12 fds**, encerramento
**0,01 s**. `advbr-websigner` nativo (Softplan 2.15.0, sem PIN) respondeu
`getVersion` em **313,3 ms / 236,4 ms / 231,1 ms** após a atualização. As
referências do Codex para 2.1.0-2 eram mediana 213,76 ms no Softplan em
isolamento, ~25 MiB RSS, 5 threads, 17 fds; não há alegação de ganho, apenas
manutenção do caminho atual. Nenhum flag znver4/x86_64_v4 foi adicionado.

## 9. Namcap — classificação

- **Host (`advbr-websigner`):** avisos `xorg-xwayland`, `libx11`, `binutils`
  possivelmente não necessários; são usados em runtime (`Xwayland`, `libX11`,
  `readelf` em `advbrctl`). Falso positivo da análise estática, mantidos.
- **Binários proprietários (`advbr-safesign`, `advbr-certisign`):** falta de
  FULL RELRO/PIE, unstripped, bibliotecas não usadas e dependências implícitas
  `libstdc++/libgcc` — propriedades dos binários do fornecedor; não podem ser
  alteradas sem remendar executável, proibido.
- **`advbr-softplan`:** bibliotecas não usadas/implicitamente satisfeitas e
  dependências declaradas; binário do fornecedor inalterado.
- **`advbr-native`:** dependências de metapacote sinalizadas como não usadas
  (é um metapacote sem arquivos executáveis), esperado.
- **`advbr-certisign`:** referências a módulos Python do host não reconhecidas
  pelo namcap (host é dependência declarada); `Dependency included, but may not
  be needed ('advbr-websigner')` é falso positivo do launcher Python.
- **PKGBUILD:** `Missing Maintainer tag` nos componentes
  (`advbr-safesign`, `advbr-softplan`, `advbr-certisign`, `advbr-native`); não
  foi adicionado comentário para não alterar o hash/histórico dos artefatos
  canônicos de componente. Sem erros `E:`.

## 10. Cofre e procedimento exato de recuperação

- O aplicativo legado, seus dados e remotos foram removidos em 14/12/2026 a
  pedido do usuário; a estação opera exclusivamente com o caminho nativo.
  Ver `docs/HOMOLOGACAO-2.1.0.md` §3.1.
- Cofre preservado: `/var/lib/advbr-migration/20261214T164954-v1no193b`,
  estado `aplicado`, backups `0600` (hashes `692f18f2…` e `bfa4d71b…`),
  proprietário/perms `root:root 0700`.
- **Recuperação para 2.0.0-4 (não executada de verdade nesta sessão):**

```bash
# 1. fechar Firefox e confirmar ausência de operação em andamento
pgrep -a 'firefox|websigner|cswebsigner|advbr-websigner|pacman|paru|snapper'
# 2. validar o estado atual e os artefatos aprovados
python3 -I scripts/verify-package-set.py --manifest dist/rc3/approved-sets.json --installed
# 3. restaurar manifestos locais (se aplicável)
scripts/firefox-native.py --restore
# 4. remover componentes e metapacote, sem tocar no host antes do cofre
sudo pacman -R --noconfirm advbr-native advbr-certisign advbr-softplan advbr-safesign
# 5. restaurar os quatro caminhos do SafeSign/módulo do cofre explícito
sudo /usr/bin/advbrctl migrate --rollback=/var/lib/advbr-migration/20261214T164954-v1no193b
# 6. reinstalar o host 2.0.0-4 aprovado
sudo pacman -U --noconfirm dist/rc3/packages/historico/advbr-websigner-2.0.0-4-any.pkg.tar.zst
# 7. conferir hashes/links/pacman (o script advbr-rc2.py reverter automatiza o
#    mesmo fluxo validando conjuntos aprovados e cofre explícito)
```

O script local atualizado também aceita `reverter` com validação de conjunto
aprovado; não foi executado rollback real da estação.

## 11. Limitações dos binários proprietários e riscos residuais

- Binários do fornecedor (SafeSign, Softplan/Lacuna, Certisign) não têm código
  fonte nem termos de redistribuição localizados; não foram modificados;
  comportamento interno, cache de PIN e tratamento de memória não são
  auditáveis aqui.
- SafeSign/Softplan/Certisign canônicos preservam `.BUILDINFO` da construção de
  homologação anterior; o payload instalado foi comparado byte a byte com
  reconstruções limpas desta etapa e é idêntico.
- Validação de instalação/rollback foi feita em overlay descartável sobre a base
  do host, não em chroot Arch Linux puro com dependências obtidas do zero.
- O ciclo de ativação systemd de usuário foi validado pelo Codex no RC2
  (PIDs 190414/190425); nesta etapa foi verificado apenas
  `systemd-analyze --user verify` e que as unidades estão inativas/paradas.
- Testes físicos pós-atualização, assinatura/cancelamento, token físico,
  suspensão e fechamento real do Firefox continuam pendentes do usuário.
- Isolamento efetivo do Brave foi observado apenas nos processos já em execução,
  sem autenticação nem forçar acesso ao smartcard.
- A configuração personalizada da extensão Certisign continua preservada; a
  opção padrão AET não foi testada em perfil descartável do Firefox nesta etapa.
- Não há promoção estável recomendada por este executor; a classificação final
  para produção depende da auditoria independente do Codex.

## 12. Comandos para o Codex reproduzir a auditoria

```bash
cd ~/Projects/advbr-websigner
git status -sb
git diff --check
git log --oneline --decorate --all -30
git tag --list
git show --stat v2.1.0-rc.3
# fonte e hashes (dois candidatos)
sha256sum dist/rc3/advbr-websigner-2.1.0.tar.zst dist/rc3/packages/*.pkg.tar.zst
sha256sum dist/201-rc3/advbr-websigner-2.0.1.tar.zst dist/201-rc3/packages/*.pkg.tar.zst
./scripts/make-source-tarball.sh v2.1.0-rc.3 /tmp/audit-check
cmp dist/rc3/advbr-websigner-2.1.0.tar.zst /tmp/audit-check/advbr-websigner-2.1.0.tar.zst
# testes (rodar em cada branch)
env -u LD_LIBRARY_PATH ./scripts/run-tests.sh -v
PYTHONPYCACHEPREFIX="$(mktemp -d)" python3 -m compileall -q src bin scripts tests
bash -n reapply.sh; for s in scripts/*.sh; do bash -n "$s" || exit 1; done
shellcheck reapply.sh scripts/*.sh
systemd-analyze --user verify integrations/systemd/*
# instalação e integridade
for p in advbr-websigner advbr-safesign advbr-softplan advbr-certisign advbr-native; do
  pacman -Q "$p"; pacman -Qkk "$p"
done
env -u LD_LIBRARY_PATH advbrctl doctor
for c in check-deps check-browser check-native check-packages check-pcsc check-pkcs11 check-isolation check-signer status; do
  env -u LD_LIBRARY_PATH advbrctl "$c"
done
readelf -d /usr/lib/advbr/safesign/libaetpkss.so | grep SONAME
pacman -Qo /usr/lib/libaetpkss.so /usr/lib/libaetpkss.so.3 /pkcs11/adv-br.so
readlink -f /usr/lib/libaetpkss.so /usr/lib/libaetpkss.so.3 /pkcs11/adv-br.so
stat -c '%U:%G %a %n' /usr/lib/advbr/safesign/libaetpkss.so
python3 - <<'PY'
import ctypes, os
names = ("/usr/lib/libaetpkss.so", "/usr/lib/libaetpkss.so.3", "/pkcs11/adv-br.so")
for n in names: assert os.path.isfile(n), n
for n in names[1:]: assert os.path.samefile(names[0], n), n
assert ctypes.CDLL("libaetpkss.so")._handle == ctypes.CDLL("libaetpkss.so.3")._handle
print("SafeSign e SONAME validados.")
PY
python3 -I scripts/verify-package-set.py --manifest dist/rc3/approved-sets.json
python3 -I scripts/verify-package-set.py --manifest dist/rc3/approved-sets.json --installed
systemctl is-active pcscd.socket
lsusb -d 1059:0017
# (comandos do aplicativo legado removidos — instalação 100% nativa)
sudo ls -la /var/lib/advbr-migration/20261214T164954-v1no193b
```

Para reconstruir em ambiente descartável: `scripts/prepare-arch.py
<dir-novo> --vendor vendor` e, em cada receita, `makepkg --printsrcinfo`,
`makepkg --verifysource`, `makepkg --cleanbuild --clean`, `namcap PKGBUILD` e
`namcap ./*.pkg.tar.zst` (Host 2.1.0 exige dependências locais; o metapacote
`1-3` exige host `2.1.0-3` e SafeSign `20261203-3` instalados/disponíveis no
banco consultado pelo `makepkg`, sem `--nodeps`).


## 13. Adendo pós-rc.3 — confirmação do usuário, tutorial e pacote 2.1.0-4

Após a publicação do `v2.1.0-rc.3`, o usuário confirmou os testes pós-rc.3
(“Testei. Deu tudo certo por enquanto”) e autorizou registrá-los em
`docs/HOMOLOGACAO-2.1.0.md` como **APROVADO PELO USUÁRIO** (relato global, sem
detalhamento item a item; a validação criptográfica de PDF assinado continua
NÃO VERIFICADA porque o arquivo disponível não tem assinatura incorporada).

Nesta etapa foram adicionados o tutorial de instalação CachyOS/Arch em
`README.md` e `docs/installation.md`, sem alteração no código de execução. Como
esses documentos entram no tarball do host, o pacote foi revisado para
`advbr-websigner 2.1.0-4`:

- fonte: `9fabcdac07da08f34013c0384641316c7bd895544a05ab93d435aa0858694964`
  (`advbr-websigner-2.1.0.tar.zst` em `dist/rc4/`);
- pacote host: `6389f187f29dad2bdf300fe0a17733c6f0f06a0214ab8e15329553ed85703fde`
  (`advbr-websigner-2.1.0-4-any.pkg.tar.zst`);
- componentes canônicos inalterados: SafeSign `20261203-3` (`46f1d91d…`),
  Softplan `20261203-2` (`e9b92563…`), Certisign `20261203-2` (`066a4a02…`),
  metapacote `1-3` (`e85d8022…`);
- `check()` do makepkg: 276 testes OK (6 pulados, 23,271 s); instalação via
  `pacman -U`, `pacman -Qkk` 65 arquivos 0 alterados e
  `verify-package-set --installed` → conjunto `rc4-2.1.0-4`;
- `dist/rc4/approved-sets.json` inclui os conjuntos históricos (`rc2`,
  `rc2-safe3`, `rc3`) e `rc4-2.1.0-4`; `dist/rc3/` foi preservado.
- O `docs/HOMOLOGACAO-2.1.0.md` registra a confirmação do usuário e a ressalva
  de o relato ser global, sem atribuir detalhamento item a item que não foi
  fornecido.

Esta é a base publicada em `main`, `feat/native-arch-2.1` e na tag local
`v2.1.0-rc.4` (patch release documental do rc.3); a linha `2.0.1` permanece em
`v2.0.1-rc.3` (`964e808`) e as tags antigas foram preservadas.


## 14. Adendo final — remoção do backend legado e pacote 2.1.0-5

A pedido do usuário, após confirmação dos testes pós-rc.3, foi removido o
backend por aplicativo externo e todo o suporte/documentação correspondente:

- código: removidos o backend alternativo/legado de `choose_backend`,
  `ADVBR_ALLOW_LEGACY_COMPONENTS`, a árvore externa de componentes, a opção de
  CLI correspondente e o diretório `reference/` da implementação 1.x;
- documentação ativa: README, instalação, componentes, configuração,
  arquitetura, testes, benchmarks, compatibilidade, troubleshooting e AGENTS
  atualizados para o caminho exclusivamente nativo; a busca textual no
  repositório não retorna ocorrências do termo antigo;
- sistema: aplicativo legado, runtimes, dados de usuário, wrappers locais,
  manifesto local antigo, módulo p11-kit de usuário antigo e remotos locais
  removidos; a estação usa apenas os pacotes nativos `advbr-websigner 2.1.0-5`,
  `advbr-safesign 20261203-3`, `advbr-softplan 20261203-2`,
  `advbr-certisign 20261203-2` e `advbr-native 1-3`;
- pacote `advbr-websigner 2.1.0-5`: fonte
  `01c5fd7d91110afe038a6cb8641e736b2438562673a7b451ffc2939289cc9faa`, pacote
  `c6ffd5cbb357a2a554485672b1007b1910034f25f2322f796bb31a2fccc25957`;
  `check()`/makepkg: 275 testes OK (6 pulados), `pacman -Qkk` 65 arquivos 0
  alterados e `verify-package-set --installed` → `rc5-2.1.0-5`;
- `dist/rc5/approved-sets.json` mantém os conjuntos históricos e adiciona
  `rc5-2.1.0-5`; `dist/rc3/` e `dist/rc4/` preservados.
