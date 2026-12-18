# CHANGELOG — advocacia-linux (fork Debian do advbr-websigner)

Formato: versão, data, o que mudou e por quê. Só entra aqui o que foi
**executado e verificado** nesta árvore; o que ainda não foi verificado fica
marcado como tal.

## Auditoria pré-publicação e publicação — 2026-12-18 (repo público `advocacia-linux-debian`, MIT)

- **Auditoria final com revisão independente** (subagente read-only) + verificação
  factual com `objdump` nos binários de `vendor/`. Findings bloqueantes
  confirmados e corrigidos; o que não foi aplicado está justificado abaixo.
- **Dependências corrigidas por evidência (não por tradução do PKGBUILD):**
  `libaetpkss.so` exige `libgdbm_compat.so.4` (→ `libgdbm-compat4|libgdbm-compat4t64`,
  pacote separado no Debian) e `libstdc++.so.6` (→ `libstdc++6` em safesign e
  softplan; `gcc-libs` do Arch fornecia libgcc_s E libstdc++). Alternativas
  `nome|nomet64` para libssl3, libglib2.0-0, libgtk-3-0, libgdbm6.
- **Matriz de releases corrigida:** a maior GLIBC exigida pelo SafeSign é
  **2.38** (medida) → `libc6 (>= 2.38)` no `advbr-safesign`; conjunto completo
  só em **Debian 13+ / Ubuntu 24.04+**. Debian 12/Ubuntu 22.04 foram removidos
  da documentação como alvos.
- **Endurecimento:** `prepare-debian.py` agora falha (fail closed) com árvore
  Git suja, reprova payload versionado via `git ls-files`, valida formato e
  nome do pin `orig.sha256`, e o PRUNE exclui `vendor/`/`components/`/`pkg/` da
  raiz; loops dos `rules` com `set -e`; `stage-vendor.sh` com allowlist exata
  de 8 arquivos em `res/`, recusa de symlinks e campo `origem` corrigido.
- **Documentação:** tutoriais corrigidos (glob de build que casava com os
  tarballs orig, instrução de primeiro registro de pin que já vem versionado,
  referência errada de etapa de migração); docs instalados com curadoria e
  subdiretório `docs/` preservado; notas de topo em `docs/components.md` e
  `docs/certisign-safesign.md` (herdados do Arch); fatos do AGENTS.md
  atualizados (275 testes, módulo `diag`).
- **Licença:** **MIT** definida pelo autor para o código próprio; `LICENSE`
  adicionado, `NOTICE` reescrito (sem a contradição "nunca empacotado" — agora
  "empacotado apenas localmente, sem redistribuição") e `debian/copyright` do
  pacote principal e do metapacote sob MIT. SHA256SUMS dos 4 componentes
  regerados por causa do NOTICE novo.
- **Não aplicado, com justificativa:** migração de `/pkcs11` e `/opt` para
  caminhos conformes (são exceções deliberadas de compatibilidade, sem evidência
  de consumidores — documentadas em docs/debian.md §7); reescrita integral dos
  docs herdados do Arch (notas de topo em vez de reescrita); limpeza de
  caminhos com `~` em docs herdados (não expõem usuário e o original já é público).
- **Publicação:** repositório público
  `https://github.com/Gatuno-linux/advocacia-linux-debian` (decisão do dono;
  push autorizado). Build real de `.deb` continua **NÃO verificado** — não há
  dpkg/debhelper nesta estação; pendência de validação em Debian 13/Ubuntu 24.04.
- **Pendência menor:** o `vendor/MANIFEST.json` local (gitignored) tem o campo
  `origem` gravado errado por uma versão antiga do `stage-vendor.sh`; o script
  foi corrigido, e o manifesto pode ser regenerado a partir da origem real.

## Fork Debian "advocacia-linux" — 2026-12-18 (pacotes Debian 2.1.0-1 / 20261203-1 / 1-1)

- **Origem:** cópia do advbr-websigner 2.1.0-5 (Arch) em
  `~/Projects/advocacia-linux`, com código-fonte **idêntico** (escopo decidido
  pelo dono: só o empacotamento muda). Repositório Git local novo, sem remoto.
- **Empacotamento:** `packaging/arch/` (PKGBUILD) substituído por
  `packaging/debian/` (debhelper, formato `3.0 quilt`) com os cinco pacotes;
  `scripts/prepare-arch.py` + `make-source-tarball.sh` substituídos por
  `scripts/prepare-debian.py` (tarballs orig determinísticos `.tar.xz`,
  verificação de `orig.sha256` e de `SHA256SUMS` por componente).
- **Dependências mapeadas Arch→Debian** (xwayland, libx11-6, pcscd +
  libpcsclite1, xauth, libssl3, libgdbm6, libgtk-3-0 etc.); `umbriel` sem
  equivalente no Debian → fallback documentado; metapacote ganhou `pcscd`.
- **Verificado nesta árvore:** suíte de testes e validações estáticas
  (resultados no commit); construção real de `.deb` **NÃO verificada** — não há
  dpkg/debhelper nesta estação; deve ocorrer em Debian/Ubuntu.
- **Pendências (docs/debian.md §5):** `ctl.py`/`migration.py`/`package_sets.py`
  ainda chamam `pacman`; port para `dpkg` não feita por escopo.
- **Observação ao projeto original:** os `.SRCINFO` Arch estão desatualizados
  para `integrations/pkcs11/advbr-safesign.module` e `docs/components.md`
  (commit `318f9fb` posterior às receitas); os `SHA256SUMS` Debian usam o
  estado atual dos arquivos.

## 2.1.0 — 2026-12-14 (não publicado; candidato `v2.1.0-rc.5` / pacote `2.1.0-5`)

- **Remoção total do backend legado:** removidos o backend por aplicativo
  externo, o caminho de rollback correspondente, `ADVBR_ALLOW_LEGACY_COMPONENTS`,
  a opção de linha de comando correspondente, os exemplos de integração e o
  diretório `reference/` da implementação 1.x. O código executa exclusivamente os componentes nativos
  instalados; `ADVBR_BACKEND=auto|native` seleciona o backend nativo e qualquer
  outro valor falha explicitamente.
- **Documentação e tutorial:** README e docs/installation agora descrevem a
  instalação nativa sem mencionar o aplicativo legado (payload proprietário em
  `vendor/` fornecido pelo usuário); `scripts/stage-vendor.sh` exige diretório
  de origem explícito; benchmarks e demais documentos ativos foram limpos.
- **Higiene do sistema e homologação:** usuário removeu o aplicativo legado e
  seus dados; `docs/HOMOLOGACAO-2.1.0.md` registra os testes pós-rc.3
  aprovados pelo usuário e mantém a ressalva de PDF assinado não validado
  criptograficamente. Testes da suíte: 275 (um teste do backend legado
  removido) em duas rodadas e no `check()` do `makepkg`.

## 2.1.0 — 2026-12-14 (não publicado; candidato `v2.1.0-rc.4` / pacote `2.1.0-4`)

- **Tutorial de instalação no CachyOS/Arch:** README.md e docs/installation.md
  agora trazem o passo a passo completo de dependências, `stage-vendor.sh`,
  `prepare-arch.py`, construção/instalação do host, migração condicional do
  SafeSign, componentes, metapacote, manifestos do Firefox, configuração da
  extensão Certisign, verificação e rollback/remoção.
- **Homologação registrada:** `docs/HOMOLOGACAO-2.1.0.md` registra a confirmação
  global do usuário após o rc.3 (“Testei. Deu tudo certo por enquanto”), com a
  ressalva de não haver detalhamento item a item e de a validação criptográfica
  de PDF assinado continuar não verificada (arquivo disponível sem assinatura).
- **Pacote:** `advbr-websigner 2.1.0-4` reempacota o host com a documentação
  atualizada; componentes `advbr-safesign 20261203-3`, `advbr-softplan
  20261203-2`, `advbr-certisign 20261203-2` e `advbr-native 1-3` permanecem
  inalterados. Nenhuma mudança no código de execução foi feita além da
  documentação/tutorial.

## 2.1.0 — 2026-12-14 (não publicado; candidato `v2.1.0-rc.3`)

Finalização do caminho nativo após a RC2 e a homologação física assistida.

### Correções desta revisão

- **SONAME do SafeSign (`advbr-safesign 20261203-3`):** o PKGBUILD agora instala
  `/usr/lib/libaetpkss.so.3 -> advbr/safesign/libaetpkss.so`, com verificação de
  mesmo inode, para a opção padrão “Dispositivos SafeSign AET” da extensão
  Certisign WebSigner. O pacote foi validado (SHA-256, `pacman -Qkk`,
  `readelf -d`, `ctypes` e `C_GetSlotList(tokenPresent=True)` = 1 token), sem
  módulo p11-kit adicional.
- **Reversão compatível com atualização de pkgrel:** novo
  `src/advbr_websigner/package_sets.py`, utilitário
  `scripts/verify-package-set.py` e testes de conjuntos aprovados. Aceita o
  conjunto RC2 com SafeSign `20261203-3` e subconjuntos de instalação
  interrompida, recusa misturas/versões arbitrárias/hash divergente/alteração
  posterior e preserva o retorno completo a `advbr-websigner 2.0.0-4` com cofre
  explícito. O roteiro local `advbr-rc2.py` foi atualizado e a cópia original
  preservada.
- **Diagnóstico (`ctl.py`, novo `firefox.py`):** `check-native` valida host,
  manifestos de componente, recursos do Certisign, dependências ELF, SONAME,
  links do SafeSign e separa componente instalado de integração funcional não
  verificada. `check-browser` separa manifesto instalado × efetivamente
  selecionado (sombreamento), valida extensões ativas/desativadas/ausentes ou
  desconhecidas via `profiles.ini`/`extensions.json`, sem abrir dados pessoais.
  `check-pkcs11` distingue links de módulos reais e rotula isolamento do Brave
  como configuração, com aviso separado de isolamento efetivo não observado.
  `check-packages` inclui posse de `libaetpkss.so.3` e consulta inconclusiva.
- **Cliente:** credencial de par indisponível (`SO_PEERCRED == -1`) também é
  recusada no lado cliente, fechando os dois sentidos do socket.
- **Testes:** 276 testes no total (novos grupos `unit/test_package_sets.py` e
  `regression/test_diagnostics_final.py`, mais regressão de credencial no
  cliente), sem removê-los; duas rodadas completas previstas na auditoria.
- **Documentação:** README, AGENTS, docs de instalação, configuração,
  componentes, migração, reversão, testes, solução de problemas e
  `docs/HOMOLOGACAO-2.1.0.md`/`docs/AUDITORIA-FINAL-CODEX.md`. Construção limpa
  em diretório descartável; nenhuma otimização especulativa de runtime foi
  aplicada porque o caminho quente não mudou e as medições não demonstraram
  ganho.

## 2.1.0 — 2026-12-14 (não publicado; candidato `v2.1.0-rc.1`)

Caminho nativo completo para Arch Linux/CachyOS, sem dependência obrigatória do
backend legado: componentes descobertos por manifesto, migração reversível do SafeSign
e pacotes Arch por componente.

### Componentes nativos

- **`components.py`**: descoberta por `component.json` (nome em lista fechada,
  executável dentro de `/usr`, `/opt`, `/usr/local`, `$HOME` ou da própria
  árvore, recursos conferidos). Manifesto inválido é registrado e o layout
  antigo `<raiz>/<nome>/bin/<nome>` continua valendo na mesma raiz.
- **`paths.py`**: `/usr/lib/advbr/components` e `~/.local/lib/advbr/components`
  entram na busca; a árvore `~/.var/app/...` sai da lista padrão e só volta com
  `ADVBR_ALLOW_LEGACY_COMPONENTS=1`.
- **`backend.py`**: `resolve_component` usa a declaração; backend nativo não
  consulta backend legado para decidir disponibilidade.
- **`bin/advbr-certisign`**: lançador do mesmo host com `--component=certisign`.

### Migração (A5)

- **`migration.py`**: plano somente leitura dos quatro caminhos do SafeSign;
  `--apply` copia para cofre `0700` (arquivos `0600`, hash conferido) e só então
  remove o original; `--rollback` restaura arquivo e link com verificação de
  hash. Alvo de pacote é recusado. `/pkcs11/adv-br.so` é registrado como link e
  removido — não é recriado, porque nada o referencia (verificado).

### Diagnóstico (Passo 16)

- `advbrctl check-native`, `check-packages`, `check-isolation` e `migrate`
  (`--apply`, `--rollback`); `doctor` passa a mostrar a matriz de prontidão e
  marca "teste físico" como **não verificado**, nunca como aprovado.

### Empacotamento (Passo 15)

- `advbr-safesign` (depende de `openssl-3`, `gdbm`, `pcsclite`, `gcc-libs` —
  descobertos com `ldd`/`pacman -Qo`), `advbr-softplan`, `advbr-certisign`
  (ELF em `/usr/lib/certisign-websigner` + link `/opt`, porque o binário abre
  `/opt/certisign-websigner/res/*.glade` por caminho fixo), `advbr-native`.
- `scripts/stage-vendor.sh` prepara o payload local e registra sha256; `vendor/`
  e as cópias de fonte do makepkg ficam fora do Git.

### Testes

- 224 testes (160 + 45 de regressão da auditoria + 19 de componentes nativos,
  migração e diagnóstico), três rodadas OK.

## 2.0.1 — 2026-12-14 (não publicado; candidato `v2.0.1-rc.1`)

Correção integral dos 11 itens da auditoria independente do Codex sobre o
2.0.0-4 (`~/Documents/Codex/2026-12-14/q-2/outputs/Auditoria-AdvBr.md`).
Matriz item a item em `docs/audit-remediation.md`.

### Segurança

- **Credencial de par deixou de ser opcional** (M3): `SO_PEERCRED` ilegível
  agora **recusa** a conexão. Antes, ausência de informação era tratada como
  ausência de restrição.
- **Canal administrativo separado** (M3): `advbrctl` usa `<runtime>/ctl.sock`;
  o socket do navegador recusa `advbr_ctl`, e mensagem com `command` **e**
  `advbr_ctl` é erro de protocolo em vez de escolha por precedência.
- **Componente validado antes de derivar caminho** (M3): só `websigner` e
  `certisign`; nenhum nome vindo de mensagem vira socket, trava ou diretório.
- **Daemon recusa root** (M4); `ADVBR_ALLOW_ROOT_DAEMON` existe só para teste.
- **stderr de terceiro não é mais gravado cru** (M4): `ADVBR_BACKEND_STDERR=1`
  liga leitura sanitizada (40 linhas, `security.sanitize`, log do projeto).
- **Ambiente do filho virou lista de permissão** (M4): de `display_env` só
  passam `DISPLAY` e `XAUTHORITY`; `LD_LIBRARY_PATH` só com as bibliotecas do
  próprio componente.

### Concorrência e confiabilidade

- **Fila com ciclo de vida explícito** (A1): novo `lifecycle.py` com
  `RequestTicket`, prazo absoluto desde a entrada na fila
  (`ADVBR_QUEUE_TIMEOUT`, 600 s), limite de 8 pendentes e três portões
  (parada, expiração, cliente desconectado) reavaliados **antes e depois** de
  obter `request_lock`. Entrega iniciada nunca é cancelada nem repetida.
- **Escrita não bloqueante com prazo** (A2): `write_frame_fd` usa `select` +
  prazo monotônico (`ADVBR_WRITE_TIMEOUT`, 5 s) e classifica o desfecho em
  `NOT_SENT` só quando nenhum byte saiu.
- **Leitura de resposta sem `poll()` como prova** (A2): o canal drena os dados
  disponíveis antes de concluir que o componente morreu sem responder —
  resposta válida seguida de `exit` imediato passou a ser lida.
- **Framing inválido não escapa** (A2): `FramingError` em `handle_request`
  vira `advbr_indeterminate` e o canal é descartado.
- **Janela de consentimento** (A3): alvo único + laço que aplica o último
  estado e repete enquanto houver pedido novo; tarefa de sessão gráfica antiga
  é descartada por geração (`_ui_generation`).

### Integração

- **Socket herdado do systemd** (M1): `close_listening(server, owned=…)` não
  aplica `shutdown` no descritor do systemd; o laço principal usa `select` e um
  `WakePipe` para acordar sem tocar no socket.
- **Diagnóstico honesto** (M2): novo `pkcs11.py` resolve módulos por
  precedência (usuário sobre sistema), respeita `enable-in: none`, identifica
  duplicidade por inode/`remote` em vez do nome do arquivo, exige `brave`,
  `brave-browser` e `brave-origin` em todo módulo ativo e verifica a biblioteca
  **configurada** (não a cópia de `.var/app`).
- **Certisign** (A4): comando de backend legado por fornecedor
  (`--command=adv-br-assinador … certisign`); caminho nativo não verificado gera
  erro explícito, nunca queda silenciosa. Migração nativa fica para a 2.1.0.
- **Instalador** (M5): `reapply.sh --dry-run/--check` são 100 % somente
  leitura (provado por hash da árvore), instalação usa staging + troca atômica,
  detecta dono pacman e o rollback confere o manifesto efetivo do Firefox.
- **Argumentos do Firefox** (M5): `cli.filter_browser_arguments` aceita os dois
  posicionais do contrato, repassa opções conhecidas e recusa desconhecidas.

### Testes e empacotamento

- **Display reservado por dois processos (achado próprio, D1)**: `flock` em
  `.X<n>-advbr-claim` reserva o número de forma atômica, e `start()` só aceita o
  display quando o PID de `/tmp/.X<n>-lock` é o do próprio filho — existência de
  socket deixou de ser prova de posse. Duas suítes concorrentes passaram de
  `FAILED (failures=1)` para `OK`.
- Suíte de **205** testes (160 + 45 de regressão da auditoria) em
  `tests/regression/test_audit_remediation.py`; três rodadas consecutivas OK.
- `tests/support.py` identifica processo por PID + `starttime` e por
  `environ` de sessão: acabou o falso positivo de órfão entre execuções
  concorrentes (B1).
- `scripts/make-source-tarball.sh` inclui `tests/` (o `check()` do PKGBUILD
  roda a suíte inteira, não só sintaxe).

## 2.0.0-4 — 2026-12-13

Correção do compositor Umbriel (leitura da primeira linha de
`umbriel subscribe`, uso de `window-minimize`). Requisito da auditoria.

## 2.0.0 — 2026-12-12

Primeira entrega nativa: daemon de sessão, host de Native Messaging,
Xwayland dedicado com Xauthority por sessão, backend nativo do Softplan e
backend backend legado de rollback. 160 testes.
