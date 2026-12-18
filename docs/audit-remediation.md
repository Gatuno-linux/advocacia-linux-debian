> Histórico até RC1. Para o RC2 consulte [RC2.md](RC2.md), [components.md](components.md) e [migration.md](migration.md).

# Matriz de correções da auditoria — 2.0.1

Fonte: `~/Documents/Codex/2026-12-14/q-2/outputs/Auditoria-AdvBr.md`
(revisão independente do **2.0.0-4**, commit `5451d4eb`). Cada linha registra o
que foi reproduzido, a causa, a correção e o teste que impede a volta.

Legenda de estado: **CORRIGIDO** (implementado e coberto por teste),
**CORRIGIDO/PARCIAL** (parte depende da 2.1.0), **BLOQUEADO** (depende de
recurso proprietário ou de decisão do dono), **NÃO VERIFICADO** (exige o
usuário, PIN ou hardware).

| ID | Descrição | Arquivo/função | Evidência inicial | Reprodução | Causa raiz | Correção | Teste | Estado |
|---|---|---|---|---|---|---|---|---|
| **A1** | Execução tardia de pedidos na fila | `daemon.py` `serve_client`, `_dispatch_request`; novo `lifecycle.py` | auditoria: manipulador recebeu chamada após `request_stop` | `tests/regression/test_audit_remediation.py::QueueLifecycleTests` | lida a mensagem, esperava `request_lock` e executava **sem reavaliar** parada/expiração/cliente | `RequestTicket` com estados (`recebida`→`na_fila`→`cancelada`/`entrega_iniciada`→…), prazo absoluto desde a fila (`ADVBR_QUEUE_TIMEOUT`, padrão 600 s), limite `MAX_PENDING=8`, `wait_for_slot` reavalia parada, expiração e `peer_closed` **antes e depois** da trava; entrega iniciada nunca é cancelada | `test_ticket_*`, `test_wait_for_slot_*`, `test_segundo_cliente_desconectado_nao_chega_ao_assinador`, `test_encerramento_com_cliente_na_fila_nao_entrega` | CORRIGIDO |
| **A2** | Escrita bloqueante e respostas malformadas | `channel.py` `write_frame_fd`/`read_frame_fd`/`SignerProcess.receive`; `client.py`; `daemon.py` `handle_request` | 2 MiB pendentes após 500 ms em pipe sem leitor | `CommunicationTests` | `os.write` bloqueante sem prazo; `poll()` usado como prova de "morreu sem responder"; `FramingError` escapava de `handle_request` | escrita não bloqueante com `select` + prazo monotônico (`ADVBR_WRITE_TIMEOUT`, 5 s); `NOT_SENT` só sem nenhum byte; drenagem antes de concluir morte; `FramingError` vira `advbr_indeterminate` e descarta o canal; limite de saída checado no daemon e no cliente | `test_escrita_em_pipe_sem_leitor_expira`, `test_resposta_valida_seguida_de_saida_imediata`, `test_resposta_de_zero_bytes_e_recusada`, `test_resposta_acima_do_limite_e_recusada`, `test_comando_desconhecido_nao_e_idempotente` | CORRIGIDO |
| **A3** | Janela de consentimento escondida (corrida) | `daemon.py` `_schedule_window_sync`/`_window_loop`/`_sync_window` | 0→1 janela produziu só o comando "ocultar" | `WindowSyncTests` | pedido novo era **descartado** se uma sincronização estivesse viva | alvo único (`_window_target`) + laço que aplica o último estado, repete enquanto houver pedido novo e descarta tarefa de sessão gráfica antiga (`_ui_generation`) | `test_zero_para_uma_janela_revela`, `test_uma_para_zero_esconde`, `test_ultimo_estado_prevalece_em_eventos_rapidos`, `test_atualizacao_durante_ipc_nao_e_descartada`, `test_sessao_grafica_trocada_descarta_tarefa_antiga` | CORRIGIDO |
| **A4** | Certisign e independência do backend legado | `backend.py` `backend legadoBackend.argv`, `choose_backend`, `pkcs11_module_path` | chave `certisign` gerava o `websigner` da Softplan | `test_backend_*` (2.1.0) | comando de backend legado único para os dois fornecedores; queda silenciosa no nativo não verificado | comando por fornecedor (`--command=adv-br-assinador … certisign`), erro explícito quando nem backend legado nem nativo validado existem | `test_legado_certisign_usa_script_do_fornecedor`, `test_auto_sem_legado_falha_explicito` | CORRIGIDO/PARCIAL (componente nativo na 2.1.0 — **BLOQUEADO**, ver §2.1.0) |
| **A5** | SafeSign fora do pacman e reversão incompleta | `packaging/arch/advbr-safesign/`, `reapply.sh`, `docs/rollback.md` | `pacman -Qo` não reconhece os quatro caminhos | `tests/packaging/`, migração em `/tmp` | arquivos copiados à mão, sem dono; rollback olhava só o wrapper de usuário | pacote local `advbr-safesign` (2.1.0) + `reapply.sh` que confere o manifesto efetivo e regrava o de usuário quando o de sistema aponta para caminho inexistente | `test_rollback_restaura_manifesto_efetivo`, `test_dry_run_*`, `test_check_nao_escreve` | CORRIGIDO/PARCIAL (pacote na 2.1.0) |
| **M1** | Socket do systemd deixa de aceitar | `daemon.py` `close_listening`, `run_daemon`, `WakePipe` | conexão seguinte deu `ECONNREFUSED` com fd duplicado | `SystemdSocketTests` | `shutdown(SHUT_RDWR)` aplicado também ao socket herdado | `close_listening(server, owned=...)`; socket herdado só fecha o descritor local; `select` + `WakePipe` interrompem o laço sem tocar no socket do systemd | `test_socket_herdado_nao_e_invalidado`, `test_socket_proprio_e_removido_no_encerramento` | CORRIGIDO |
| **M2** | Diagnóstico com falsa garantia | `ctl.py` `cmd_check_pkcs11`; novo `pkcs11.py` | doctor aprovava usando a biblioteca de `.var/app` | `DiagnosticsTests` | duplicidade pelo **nome do arquivo**, Brave aprovado por substring, dependências na biblioteca errada | resolução por módulo (usuário sobrepõe sistema, `enable-in: none` desliga), identidade por inode/`remote`, Brave exige os três nomes em **todo** módulo ativo, dependências da biblioteca configurada, estado "nativo instalado" separado de "disponível por backend legado" | `test_nomes_diferentes_mesma_biblioteca_e_duplicidade`, `test_modulo_sem_biblioteca_e_apontado`, `test_modulo_desativado_nao_conta_como_duplicata`, `test_isolamento_do_brave_exige_os_tres_nomes`, `test_usuario_sobrepoe_sistema_com_o_mesmo_nome` | CORRIGIDO |
| **M3** | Limites navegador/daemon/admin | `protocol.py`, `client.py`, `daemon.py`, `paths.py`, `security.py` | `{"command","advbr_ctl"}` era tratado como controle | `ChannelSeparationTests` | canal único e classificação por precedência; credencial ausente aceita | canal administrativo `ctl.sock` separado; `advbr_ctl` recusado no socket do navegador (cliente e daemon); mensagem ambígua é erro; `SO_PEERCRED` indisponível **recusa**; componente validado antes de derivar caminho | `test_controle_pelo_canal_do_navegador_e_recusado`, `test_controle_pelo_canal_administrativo_funciona`, `test_mensagem_ambigua_e_recusada`, `test_credenciais_indisponiveis_recusam`, `test_componente_invalido_falha_antes_do_socket`, `test_daemon_recusa_root` | CORRIGIDO |
| **M4** | Ambiente e logs do componente | `backend.py` `spawn`, `resolve_component`, `_start_sanitized_reader` | libs de todos os componentes no `LD_LIBRARY_PATH`; `display_env` reinjetava variáveis | `CommunicationTests`, `test_ambiente_do_filho_*` | merge de `display_env` sem filtro; varredura de todos os componentes | só `DISPLAY`/`XAUTHORITY` do ambiente gráfico; libs apenas do próprio componente; `stderr` de terceiros nunca gravado cru (leitura sanitizada, 40 linhas, no log do projeto); daemon recusa root | `test_ambiente_do_filho_nao_aceita_variaveis_arbitrarias`, `test_libs_de_apoio_sao_do_proprio_componente` | CORRIGIDO |
| **M5** | Instalador de usuário e argumentos | `reapply.sh`, `cli.py`, `client.py` | `--dry-run` criava diretórios; `--manifest` gravava `.novo` | `InstallerTests`, `ArgumentTests` | efeitos colaterais fora do `run`; argumentos coletados e descartados | dry-run/check 100 % somente leitura (verificado por hash da árvore), staging + troca atômica preservando a versão no ar, detecção de dono pacman, rollback que confere o manifesto efetivo, `filter_browser_arguments` (2 posicionais do Firefox ignorados; opção desconhecida recusada) | `test_dry_run_em_home_vazio_nao_cria_nada`, `test_dry_run_sobre_instalacao_existente_nao_muda_nada`, `test_check_nao_escreve`, `test_dois_posicionais_do_firefox_sao_aceitos`, `test_opcao_desconhecida_e_recusada`, `test_argumentos_demais_sao_recusados` | CORRIGIDO |
| **B1** | Documentação, testes e desempenho | `tests/support.py`, `PKGBUILD`, `scripts/bench.py`, `docs/` | órfãos procurados por cmdline; tarball sem `tests/`; `check()` só sintaxe | `OrphanTrackingTests` | identidade de processo por linha de comando | `PidTracker` (PID + `starttime`) e `processes_for_session` (identidade pelo `environ` da sessão); `tests/` dentro do tarball; `check()` roda a suíte inteira; benchmarks separados por cenário (§benchmarks) | `test_dois_assinadores_iguais_sao_distinguidos_por_pid`, `test_sem_orfao_apos_encerrar`, `test_sem_processo_orfao_apos_encerrar` | CORRIGIDO |

## Contagem da suíte

| Versão | Testes | Rodadas |
|---|---|---|
| 2.0.0-4 (referência do Codex) | 160 | 2 (relatório) |
| 2.0.1 | **205** (160 + 45 de regressão da auditoria) | 3 consecutivas + 2 concorrentes, todas OK |

## Achado adicional desta etapa — display reservado por dois processos (D1)

Encontrado pela própria validação, não pelo relatório: duas suítes rodando em
paralelo falhavam **uma** em `integration/test_xwayland_live`. Causa:
`allocate_display()` checava "socket/lock existe?" e devolvia o número sem
reservá-lo — dois processos recebiam `:70` entre a checagem e o `Popen`. Pior:
`XwaylandSession.start()` tratava a **existência do socket** como prova de que o
servidor era seu (o mesmo erro de raciocínio do M1), então o segundo processo
"subia" achando que era dono do servidor do primeiro, e o cliente X era recusado
pelo cookie do outro.

Correção em `display.py`:

- `claim_display()` reserva o número com `flock` não bloqueante em
  `.X<n>-advbr-claim` (mesmo diretório do lock, `0600`, `O_NOFOLLOW`, checagem
  de dono) — reserva atômica entre processos, que morre com o processo;
- `lock_pid()` lê o PID que o servidor X gravou em `/tmp/.X<n>-lock`, e
  `start()` só aceita o display quando o PID é o do próprio filho;
- `release_display()` devolve o número à faixa no `stop()`.

Testes: `DisplayClaimTests` (4) — reserva atômica entre processos, não
reentrega, devolução à faixa e recusa de socket de terceiro. Prova empírica:
duas suítes concorrentes antes **FALHAVAM** (`FAILED (failures=1)`); agora as
duas passam.

## O que continua fora desta versão

- **A4 nativo do Certisign**: depende dos recursos proprietários
  (`/opt/certisign-websigner/res`, `*.glade`) e de obter o pacote oficial do
  fornecedor. O caminho nativo está identificado e o diagnóstico é honesto
  sobre ele; a execução nativa não foi validada. Ver
  `AUDIT_HANDOFF_2.1.0.md`.
- **A5 pacote do SafeSign**: a receita existe e é testada em ambiente
  descartável na 2.1.0; a biblioteca proprietária continua fora do Git.
- Testes que exigem PIN, token físico, e-SAJ ou documento real: **NÃO
  VERIFICADOS** por definição desta etapa.
