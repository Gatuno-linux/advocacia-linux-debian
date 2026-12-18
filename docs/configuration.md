# Configuração

Tudo é variável de ambiente, com padrão que funciona sem configurar nada. Não há
arquivo de configuração próprio: nenhum segredo é guardado, e o que precisa ser
persistente fica no `.module` do p11-kit e no manifesto do Firefox.

## Caminhos

| O quê | Caminho |
|---|---|
| pacote Python (instalação de usuário) | `~/.local/lib/advbr-websigner/advbr_websigner/` |
| executáveis (usuário) | `~/.local/bin/advbr-websigner`, `~/.local/bin/advbrctl` |
| pacote Python (pacote Arch) | `/usr/lib/advbr-websigner/advbr_websigner/` |
| runtime privado | `$XDG_RUNTIME_DIR/advbr-websigner-<uid>/` (`0700`) |
| socket (Softplan) | `<runtime>/s.sock` (`0600`) |
| socket (Certisign) | `<runtime>/c.sock` (`0600`) |
| socket administrativo | `<runtime>/ctl.sock (Softplan) ou cert-ctl.sock (Certisign)` (`0600`) — só `advbrctl` |
| trava | `<runtime>/lock` (flock, `0600`) |
| Xauthority da sessão | `<runtime>/Xauthority-<display>` (`0600`) |
| extração do bundle .NET | `<runtime>/dotnet-extract/` (`0700`) |
| log (opcional) | `$XDG_STATE_HOME/advbr-websigner/log/advbr-websigner.log` |
| componentes | ADVBR_COMPONENTS_DIR, /usr/lib/advbr/components, árvores locais e legado sob opção explícita |

Sem `XDG_RUNTIME_DIR` válido (diretório do UID com modo `0700`), o runtime cai em
`/tmp/advbr-websigner-<uid>` — criado `0700` e revalidado a cada execução.

## Variáveis

| Variável | Padrão | Efeito |
|---|---|---|
| `ADVBR_BACKEND` | `auto` | `auto` (nativo), `native` |
| `ADVBR_COMPONENTS_DIR` | (busca) | diretório que contém `websigner/`, `certisign/`, `safesign/` |
| `ADVBR_UI_MODE` | `display` | `display` (Xwayland dedicado), `direct` (sem X dedicado), `off` |
| `ADVBR_SUPPRESS_UI` | `0` | atalho para `off` |
| `ADVBR_IDLE_TIMEOUT` | `600` | segundos sem requisição até o daemon encerrar |
| `ADVBR_NO_FIREFOX_GRACE` | `5` | segundos sem Firefox e sem cliente até encerrar |
| `ADVBR_UI_TIMEOUT` | `120` | espera inicial de um comando com UI |
| `ADVBR_NO_UI_TIMEOUT` | `20` | espera de `getVersion`/`getInfo` |
| `ADVBR_MIGRATION_ROOT` | `/` | só para teste: raiz onde a migração opera |
| `ADVBR_QUEUE_TIMEOUT` | `600` | prazo máximo de espera na fila do daemon (contado da chegada da mensagem) |
| `ADVBR_WRITE_TIMEOUT` | `5` | prazo de escrita de um quadro (socket do cliente e pipe do componente) |
| `ADVBR_ALLOW_ROOT_DAEMON` | (ausente) | só para teste: permite o daemon como root |
| `ADVBR_MAX_INBOUND` | `67108864` | teto de mensagem navegador → aplicativo (64 MiB) |
| `ADVBR_MAX_OUTBOUND` | `1048576` | teto aplicativo → navegador (1 MB, conforme a MDN) |
| `ADVBR_DISPLAY_RANGE` | `70-79` | faixa de displays do Xwayland dedicado |
| `ADVBR_DOTNET_GLOBALIZATION_INVARIANT` | `1` | globalização invariante do .NET (necessária com ICU 78) |
| `ADVBR_LOG_LEVEL` | `warn` | `debug`, `info`, `warn`, `error`, `off` |
| `ADVBR_LOG_FILE` | `0` | `1` grava log em `$XDG_STATE_HOME/advbr-websigner/log/` |
| `ADVBR_BACKEND_STDERR` | `0` | `1` conta bytes descartados, sem conteúdo |
| `ADVBR_LAUNCHER` | (argv[0]) | caminho do lançador que o daemon deve reexecutar |
| `ADVBR_LIB` | (relativo) | diretório do pacote `advbr_websigner`, para instalações fora do padrão |

### Por que `ADVBR_BACKEND_STDERR` deixou de gravar o stderr cru

O stderr do componente proprietário pode conter PIN digitado, identificação do
titular, nome de documento ou payload. Gravar isso em arquivo é criar um
vazamento permanente para resolver um problema passageiro.

Desde RC2, o leitor descarta blocos de até 4096 bytes. Só registra o total no nível debug.
O navegador não pode escolher um comando de teste. A suíte sintética define ADVBR_TEST_MODE=1 no processo isolado.
As respostas são limitadas no cabeçalho a 1 MiB. Entrega parcial fecha o canal e informa resultado indeterminado.

## Timeouts: a lógica

```
comando sem UI   → 20 s, duas tentativas (é idempotente e não toca no token)
comando com UI   → 120 s
                   +60 s a cada verificação em que há diálogo mapeado na tela
                   até 600 s no total
sem diálogo e sem resposta → indeterminado: erro explícito, sem reenvio
```

"Diálogo mapeado" é medido pelo mini-WM (`mapped_count > 0`), não por heurística
de tempo. Assim quem digita o PIN devagar não é punido, e um assinador travado
não fica pendurado para sempre.

## Opções de linha de comando

```text
advbr-websigner                    host de Native Messaging (o que o Firefox executa)
advbr-websigner --daemon           sobe o daemon
  --backend=auto|native
  --component=websigner|certisign
  --componentes=<dir>
  --compositor=umbriel|none
  --backend-cmd=<cmd>               comando de assinador alternativo (teste/diagnóstico)
advbrctl <comando> [--json] [--component=...]
```

### Comandos do `advbrctl`

| Comando | O que faz | Inicia algo? |
|---|---|---|
| `version` | versão do pacote, do Python e o caminho do executável | não |
| `status` | estado do daemon em execução, socket e display em uso | não |
| `doctor` | verificação completa (todos os grupos abaixo) | não |
| `check-deps` | dependências do wrapper e dos componentes | não |
| `check-browser` | manifestos instalados × selecionados (sombreamento), extensões WebSigner ativas/ausentes/desconhecidas | não |
| `check-pcsc` | serviço PC/SC e leitor presente | não |
| `check-pkcs11` | módulos p11-kit, identidade real (dev/inode), links do SafeSign, `DT_NEEDED`, isolamento Brave (configuração; efetivo observado só em ensaio) | não |
| `check-signer` | componentes instalados e backend escolhido |
| `check-native` | host executável, manifestos, recursos, SONAME/links/dependências do SafeSign, backend nativo, dependência externa e integração funcional (não verificada) |
| `check-packages` | pacotes `advbr-*` instalados, consulta `pacman` conclusiva e dono dos arquivos do SafeSign incluindo `libaetpkss.so.3` |
| `check-isolation` | isolamento configurado e aviso separado de isolamento efetivo não observado |
| `migrate` | plano (`--apply` aplica, `--rollback` reverte) da migração do SafeSign | não |

Nenhum comando pede PIN, lê certificado ou altera a instalação. `doctor` e os
`check-*` só consultam; a única escrita possível é a do próprio daemon quando
ele já está rodando.

### Códigos de saída do `advbrctl`

| Código | Significado | Quando ocorre |
|---|---|---|
| `0` | ok (código) | nenhuma verificação falhou; o estado textual/JSON pode ser `aviso` (ex.: Firefox fechado, isolamento efetivo não observado) |
| `1` | problema | pelo menos uma verificação `falha` (ex.: componente ausente, manifesto faltando, módulo PKCS#11 duplicado) |
| `2` | uso incorreto | comando inexistente, argumento inválido, `--component` desconhecido |
| `3` | nada aplicável | **todas** as verificações do comando foram puladas (hoje só a sessão gráfica é pulada, quando falta Xwayland; na prática o código 3 é raro) |

Aviso exit `0` é intencional: o comando não falhou, mas o texto (ou o `estado`
do `--json`) registra o aviso. Scripts que precisam distinguir aviso de sucesso
devem ler `estado` no JSON, não o código de saída.

Exemplos reais observados nesta estação:

```bash
advbrctl check-pcsc        # 0 — pcscd.socket ativo, ccid presente, token GD StarSign CUT
advbrctl check-signer      # 0 — componentes instalados e backend escolhido (aviso se o
                           #     diretório de recursos do Certisign não existir)
advbrctl check-signer      # 1 — com HOME sem nenhum componente: "diretório não encontrado"
advbrctl nao-existe        # 2 — comando desconhecido
advbrctl doctor --json     # estado no JSON: ok | aviso | problema | nao_aplicavel
```


## Certisign e SafeSign

A configuração padrão AET pela extensão Certisign WebSigner e a alternativa
personalizada `libaetpkss.so` estão detalhadas em
[certisign-safesign.md](certisign-safesign.md). O link SONAME `libaetpkss.so.3`
é verificado por `advbrctl check-native`; os módulos p11-kit continuam únicos.
