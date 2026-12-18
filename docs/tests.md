# Testes

Um comando:

```bash
./scripts/run-tests.sh            # suíte completa
./scripts/run-tests.sh -v         # com nome de cada um
./scripts/run-tests.sh -k daemon  # filtro
```

Nada toca no daemon de produção, no token ou em `$HOME`:
cada teste usa `XDG_RUNTIME_DIR`/`XDG_STATE_HOME` temporários e um assinador
sintético (`tests/fixtures/fake_signer.py`), que só implementa o enquadramento e
registra cada comando recebido em arquivo.

A suíte roda com `-W error::ResourceWarning`: descritor não fechado é **falha**,
não aviso — é o que prova ausência de vazamento.

## Grupos

| Arquivo | O que prova |
|---|---|
| `unit/test_framing.py` | quadro válido, vazio, cabeçalho truncado, corpo truncado, excessivo, EOF limpo, leitura em pedaços, socketpair |
| `unit/test_protocol.py` | idempotência, JSON inválido/tipo inesperado, chave duplicada, `command` ausente ou não-texto |
| `unit/test_security.py` | CPF/CNPJ/PIN/blob removidos, umask, `SO_PEERCRED`, trava sem seguir link, `unlink_if_owned`, stderr separado do stdout |
| `unit/test_display.py` | faixa configurável, faixa inteira ocupada → nenhum display, Xauthority privado conferido pelo `xauth`, `-ac` ausente, sessão sem binário/runtime |
| `unit/test_channel.py` | entrega classificada, prazo, prorrogação por interação, resposta excessiva, morte do processo, ausência de órfão |
| `unit/test_compositor.py` | leitura do retrato do Umbriel, mover/revelar/esconder, ausência de `niri` como argv (AST) |
| `unit/test_client.py` | comando não idempotente = 1 tentativa, idempotente = até 2, sem resposta, resposta inválida, daemon ausente, credencial de par indisponível recusada, laço stdio sem lixo no stdout |
| `unit/test_daemon.py` | `getVersion`/`getInfo` concorrentes, limite de clientes, sem vazamento de fd, sem órfão, idle, Firefox saiu, encerramento espera requisição em curso, falha antes do envio |
| `unit/test_package_sets.py` | conjuntos aprovados, atualização SafeSign `20261203-2`→`-3`, atualização parcial, falha intermediária, mistura/versão arbitrária recusada, hash/link/metadado/integridade recusados |
| `integration/test_daemon_process.py` | instância única, socket obsoleto substituído, socket symlink recusado, permissões do runtime corrigidas, SIGTERM durante requisição, log sem dado sensível |
| `integration/test_end_to_end.py` | lançador real com stdin/stdout: partida fria, `getVersion`+`getInfo` na mesma sessão, assinatura sem resposta executada uma vez, duas extensões simultâneas, EOF, mensagem inválida |
| `integration/test_native_components.py` | manifesto de componente, raízes nativas de componentes, backend nativo direto, migração (simulação, cofre, rollback) e JSON do `advbrctl` |
| `integration/test_xwayland_live.py` | Xwayland real: conexão autorizada, conexão sem cookie recusada, WM ajusta 800x600 → 340x170, cliente que morre não derruba o WM, limpeza de socket |
| `regression/test_audit_remediation.py` | cada item da auditoria do Codex 2.0.0-4 (A1–A5, M1–M5, B1, D1) |
| `regression/test_migration_rc2.py` | registro durável antes de remover, interrupção, validação integral antes de restaurar, conflito posterior recusado, cofre explícito e único |
| `regression/test_rc2.py` | revalidação antes da primeira escrita, canal parcial, chave duplicada, limite de resposta antes do corpo, controle por componente, troca de sessão, opções internas |
| `regression/test_diagnostics_final.py` | ausência de `libaetpkss.so.3`, SONAME incorreto, link quebrado, links para drivers diferentes, biblioteca indisponível, extensão Certisign ausente/desativada, perfil desconhecido, manifesto sombreado, duplicidade real de módulos, isolamento Brave apenas configurado |

## Números observados

- `2.1.0-rc.2`: 243 testes aprovados (6 pulados de Xwayland quando aplicável).
- `2.1.0-rc.3`: **276 testes** executados em duas rodadas; veja
  `AUDITORIA-FINAL-CODEX.md` para tempo, pulados e ResourceWarning.

Testes que exigem Xwayland/Wayland são pulados quando o ambiente não oferece e
ficam registrados como `skipped`; o item correspondente é **não verificado** —
nunca "aprovado".

## O que a suíte **não** prova

- assinatura de documento real e sua validação criptográfica independente;
- login em e-SAJ ou autenticação OAB (homologação física do usuário em
  `HOMOLOGACAO-2.1.0.md`);
- comportamento do token físico (inserção, remoção, suspensão do sistema);
- resposta do componente proprietário a comandos com UI (`signData`,
  `listCertificates`) — isso exige o usuário e o PIN;
- isolamento efetivo do Brave além da observação de processos reais registrada
  na homologação.
