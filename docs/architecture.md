> Histórico até RC1. Para o RC2 consulte [RC2.md](RC2.md), [components.md](components.md) e [migration.md](migration.md).

# Arquitetura

> Este documento descreve o que está implementado em `src/advbr_websigner/`.
> Cada afirmação de comportamento tem um teste correspondente em `tests/` —
> `docs/tests.md` faz o mapa.

## 1. Visão em uma tela

```
Firefox ──stdio (4 bytes LE + JSON)──► advbr-websigner (cliente)
                                          │  AF_UNIX, 0600, dir 0700
                                          ▼
                                    advbr-websigner --daemon
                                      │            │
                     pipe (Native Messaging)      └─ Xwayland :7x (-auth, 340x170)
                                      ▼                        ▲
                          websigner (Softplan/Lacuna)    mini-WM (Xlib)
                                                          Umbriel (msg)
```

## 2. Módulos

| Módulo | Responsabilidade | Por que é separado |
|---|---|---|
| `framing` | 4 bytes LE + corpo, limites, truncamento | é o contrato com o navegador; testável sem processo |
| `protocol` | classificação dos comandos, idempotência, quadro de erro | é onde vive a decisão de não repetir |
| `paths` | XDG, runtime privado, nomes de socket por componente | instalável em qualquer conta, sem caminho fixo |
| `security` | umask, `O_NOFOLLOW`, `SO_PEERCRED`, sanitização | concentra as primitivas que os testes atacam |
| `diag` | log sanitizado (stderr + arquivo opcional) | nunca escreve no stdout do protocolo |
| `compositor` | detecção de capacidade e controle de janela | isola o IPC do compositor do resto |
| `xwm` | gerenciador de janelas mínimo no Xwayland | código de Xlib com tratadores de erro |
| `display` | alocação de display e ciclo do Xwayland | onde estavam os defeitos #4 e #5 |
| `channel` | entrega e leitura de quadros com prazo | separa "não enviado" de "sem resposta" |
| `backend` | execução do assinador nativo | isola o que é proprietário |
| `daemon` | servidor de socket, limites, ciclo de vida | orquestra tudo, sem regra de protocolo |
| `client` | lado stdio | política de repetição do lado do navegador |
| `ctl` | `advbrctl` | diagnóstico somente leitura |
| `firefox` | manifestos instalados/efetivos, `profiles.ini`, `extensions.json` | separa configuração de navegador da validação de instalação |
| `package_sets` | conjuntos aprovados de pacotes, hashes e correspondência instalada | valida transição/rollback sem lista fixa de uma revisão |

## 3. Ciclo de uma requisição

1. **Firefox** executa `/usr/bin/advbr-websigner` (ou `~/.local/bin/...`) e
   escreve um quadro.
2. **Cliente** (`client.py`) lê o quadro, classifica (`protocol.classify`) e
   decide quantas tentativas pode fazer: **duas** para `getVersion`/`getInfo`,
   **uma** para o resto.
3. Se o socket não existe, o cliente **sobe o daemon** (`--daemon`,
   `start_new_session`) e espera até 8 s. Nada foi enviado ainda, então repetir
   só a conexão é seguro.
4. **Daemon** aceita, verifica `SO_PEERCRED` (mesmo UID) e serializa a
   requisição com `request_lock`, porque o protocolo do assinador é sequencial.
5. `getVersion`/`getInfo` vão para o processo **sem UI** (`_ensure_bg`). Os
   demais vão para o processo **com UI** (`_ensure_ui`), que sobe Xwayland,
   mini-WM e o assinador — uma única vez por sessão.
6. Entrega: `write_frame_fd` devolve `NOT_SENT`, `PARTIAL` ou `SENT`.
7. Espera: `read_frame_fd` com prazo. **Somente** quando há diálogo mapeado na
   tela (`wm.anything_mapped()`), o prazo é prorrogado em blocos de 60 s, até um
   teto de 600 s. Sem diálogo, o prazo é o de travamento.
8. Resposta é devolvida ao cliente e escrita no stdout.

### Resultado indeterminado

Se a requisição foi entregue e não houve resposta, o daemon:

1. **não** reenvia;
2. encerra o processo do assinador (estado desconhecido, cache contaminado);
3. devolve um quadro de erro com `code = advbr_indeterminate`;
4. mantém a conexão, mas a próxima operação exige um novo processo — e, na
   prática, um novo PIN.

Isso é o oposto do comportamento antigo, em que `handle_request` e `run_client`
podiam reenviar e produzir duas assinaturas para um único pedido.

## 4. Sessão gráfica

O `Lacuna.WebPkiCore` (Avalonia 0.10.22) desenha uma janela que não aparece
corretamente sob o Xwayland do compositor. A solução adotada é um Xwayland
**dedicado**, rootful, em `:70`–`:79`, com geometria 340x170:

- **display**: `allocate_display()` percorre a faixa e devolve o primeiro livre;
  se todos estiverem ocupados devolve `None` e o comando falha com diagnóstico
  (o wrapper antigo devolvia `:79` e reaproveitava o servidor de outro processo);
- **autorização**: cookie `MIT-MAGIC-COOKIE-1` novo por sessão, escrito em
  `Xauthority` `0600` dentro do runtime privado e passado com `-auth`; o
  servidor sobe com `-nolisten tcp`. **Sem `-ac`.** Verificado ao vivo: conexão
  sem o cookie é recusada;
- **janela**: o Xwayland rootful não tem gerenciador; sem ninguém para ajustar o
  cliente, a janela do Avalonia é desenhada maior que a raiz e aparece cortada.
  O mini-WM intercepta `MapRequest`, ajusta o cliente a 340x170, mapeia e dá
  foco. Ele roda orientado a eventos (`select` no descritor da conexão X), com
  tratador de erro X (um `BadWindow` não derruba mais o processo);
- **visibilidade**: quem sabe esconder/mostrar a janela é o compositor.
  `compositor.UmbrielCompositor` descobre a janela por
  `app_id = org.freedesktop.Xwayland` e `title = "Xwayland on :7x"` no retrato
  de `umbriel subscribe windows`, move para o scratchpad e traz de volta com
  `scratchpad-toggle`. **Nenhum comando Niri é executado** — o Niri não está
  instalado nesta estação, e o código antigo falhava em silêncio por causa disso;
- **sem IPC de compositor**: o adaptador nulo assume e a janela segue só a regra
  de janela do arquivo de configuração do compositor. O limite é registrado no
  diagnóstico, não escondido.

## 5. Decisões e o porquê

| Decisão | Motivo |
|---|---|
| Python 3 stdlib | o projeto já era assim; nova dependência exigiria justificativa e superfície de auditoria |
| um daemon por componente (socket `s.sock` / `c.sock`) | Softplan e Certisign não compartilham processo, cache nem sessão — como no arranjo atual (dois manifestos, dois executáveis) |
| autospawn em vez de serviço obrigatório | o serviço systemd de usuário é opcional (`integrations/systemd`), porque o autospawn já é comprovado e não exige unidade habilitada |
| socket activation suportada (`LISTEN_FDS`) | existe unit pronta e o daemon sabe usá-la; o padrão continua autospawn |
| nada de `sudo` no caminho de instalação de usuário | `reapply.sh` instala em `~/.local`; o pacote é a via com privilégio |
| sem `LICENSE` | autoria não formalizada; atribuir licença seria inventar informação (ver `NOTICE`) |

## 6. O que é executado de quem

| Processo | Origem | Roda como |
|---|---|---|
| `advbr-websigner` (cliente) | este projeto | usuário |
| `advbr-websigner --daemon` | este projeto | usuário |
| `Xwayland` | pacote `xorg-xwayland` | usuário |
| mini-WM | este projeto (no daemon) | usuário |
| `websigner` (Softplan/Lacuna) | componente oficial do AdvBr | usuário |
| `certisign` | componente oficial do AdvBr | usuário |

Nenhum processo deste projeto roda como root. O pacote Arch não instala nada que
rode com privilégio.

## 7. Ciclo de vida da requisição (2.0.1)

Cada mensagem vira um `RequestTicket` (`lifecycle.py`) com **prazo absoluto
contado da entrada na fila** — não da obtenção da trava:

| Estado | Significado |
|---|---|
| `RECEBIDA` | quadro completo lido do cliente |
| `NA_FILA` | aguardando `request_lock` ou vaga em `MAX_PENDING` (8) |
| `CANCELADA` | não será entregue: prazo (`ADVBR_QUEUE_TIMEOUT`), encerramento ou cliente desconectado |
| `ENTREGA_INICIADA` | o primeiro byte pode ter sido escrito no assinador |
| `ENTREGUE` / `RESPONDIDA` | operação concluída e resposta devolvida |
| `INDETERMINADA` | houve entrega e o desfecho é desconhecido — **nunca é repetida** |

A trava é reavaliada **duas vezes**: antes de esperar por ela e imediatamente
depois de obtê-la. Entre a leitura do quadro e a escrita no assinador existem
três portões — parada solicitada, prazo vencido, cliente desconectado — e
qualquer um deles cancela o ticket. Depois do primeiro byte, cancelar é
proibido: o hardware pode estar assinando, e repetir seria assinar duas vezes.

## 8. Dois canais, não um

```text
Firefox ──> host NM (stdio) ──> <runtime>/s.sock  ou  c.sock   (navegador)
advbrctl ─────────────────────> <runtime>/ctl.sock             (administração)
```

| Canal | Quem usa | Aceita |
|---|---|---|
| `s.sock` / `c.sock` | host de Native Messaging | comandos do assinador (`getVersion`, `getInfo`, `signData`, …) |
| `ctl.sock` | `advbrctl` | consulta de estado, diagnóstico, pedido de encerramento |

O canal do navegador **recusa** `advbr_ctl`, e o canal administrativo não
executa comando de assinador. Uma mensagem que traga `command` **e**
`advbr_ctl` é erro de protocolo, não escolha por precedência: ambiguidade não
é resolvida a favor de ninguém. `SO_PEERCRED` ausente significa **recusa**
(falha fechada), e o daemon se recusa a subir como root.

## 9. Componentes nativos por manifesto (2.1.0)

```text
/usr/lib/advbr/components/websigner/component.json  → bin/websigner
/usr/lib/advbr/components/certisign/component.json  → /usr/lib/certisign-websigner/cswebsigner
                                                      (recursos em /opt/certisign-websigner/res)
/usr/lib/advbr/safesign/libaetpkss.so               → módulo p11-kit do sistema
```

Ordem de busca: `ADVBR_COMPONENTS_DIR` → `/usr/lib/advbr/components` →
`~/.local/share/advbr-websigner/componentes` → `~/.local/lib/advbr/components`
→ `/usr/lib/advbr/componentes` (layout da 2.0.x).

O Certisign é o único componente com caminho fixo no binário — ele abre
`/opt/certisign-websigner/res/*.glade` por caminho absoluto (verificado com
`strings`). O pacote põe o ELF em `/usr/lib/certisign-websigner` (política do
Arch) e um link em `/opt/certisign-websigner`, que resolve o caminho do
fornecedor sem remendar o binário.


## 10. Finalização 2.1.0-rc.3 — diagnóstico e transição

- **Host e manifestos:** `check-native` verifica executabilidade dos três
  binários em `/usr/bin`, `component.json`, integridade dos oito recursos do
  Certisign, dependências ELF dos componentes, SONAME e links do SafeSign
  (`libaetpkss.so.3`) e chama `check-browser`.
- **Firefox:** `check-browser` separa manifesto instalado do efetivamente
  selecionado (incluindo sombreamento por manifesto de usuário), confere o
  destino executável e relata extensão compatível ativa, desativada, ausente ou
  desconhecida sem abrir dados pessoais. `/usr/lib64` é apenas outro nome de
  `/usr/lib` no Arch e não é contado como segundo manifesto.
- **p11-kit:** identidade do driver é `(st_dev, st_ino)` da biblioteca real;
  vários links para o mesmo inode não são módulos duplicados, mas dois
  `.module` ativos para o mesmo driver reprovam. O isolamento do Brave é
  declarado como **configuração** e o isolamento efetivo fica como aviso
  separado até observação em processo real.
- **Transição/reversão:** `package_sets.py` e `scripts/verify-package-set.py`
  aceitam apenas conjuntos aprovados no manifesto local, incluindo subconjuntos
  de instalação interrompida, recusando mistura de revisões, versões arbitrárias,
  hash divergente, link simbólico e alteração posterior. O SafeSign
  `20261203-3` (pkgrel 3) é aceito sem bloquear o retorno a `advbr-websigner
  2.0.0-4`.
