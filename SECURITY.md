# SECURITY.md — modelo de confiança do advbr-websigner

> Escopo: o daemon de sessão, o socket UNIX, o Xwayland dedicado e o processo do
> assinador. Não cobre o navegador, o token, o SafeSign nem o código do
> fabricante.

## 1. Fronteira de confiança, sem eufemismo

O wrapper roda **como o usuário**, na sessão desse usuário. Isso significa que
qualquer processo do mesmo UID já pode:

- ler a memória do daemon e do assinador (inclusive o PIN enquanto ele está em
  uso, porque o cache é do componente proprietário, não nosso);
- plantar arquivos nos diretórios do usuário;
- executar o assinador diretamente;
- falar com o socket, já que o `SO_PEERCRED` aceita exatamente esse UID.

**O modelo não promete isolamento entre processos do mesmo usuário**, e não
finge que promete. O que ele garante está na seção 2.

O que ele **impede**: outro usuário do sistema (ou processo de outro UID)
conectar-se ao socket, conectar-se ao Xwayland dedicado, ou herdar permissão de
leitura sobre os arquivos de sessão.

## 2. Garantias verificáveis

| Garantia | Como é imposta | Como verificar |
|---|---|---|
| Socket só do dono | diretório `0700` + socket `0600` + `SO_PEERCRED` | `advbrctl doctor`; `stat -c %a` no socket |
| Sem link simbólico plantado | `O_NOFOLLOW` na trava, `lstat` + recusa em socket e runtime | testes `test_security.py`, `test_daemon_process.py` |
| Runtime privado | `XDG_RUNTIME_DIR` só é aceito se for diretório do UID com modo `0700`; senão `/tmp/advbr-websigner-<uid>` com `0700` | `test_paths`, `advbrctl doctor` |
| X11 com controle de acesso | Xwayland sobe com `-auth <Xauthority privado 0600>` e cookie `MIT-MAGIC-COOKIE-1` de 16 bytes aleatórios; **sem `-ac`** | `test_xwayland_live.py` recusa conexão sem cookie |
| Sem repetição perigosa | entrega classificada `NOT_SENT`/`PARTIAL`/`SENT`; só comando idempotente e sem token pode repetir | `test_daemon.SingleExecutionTests`, `test_end_to_end` |
| Encerramento previsível | ninguém derruba o assinador com requisição em curso; `SHUTDOWN_WAIT` | `test_encerramento_espera_requisicao_em_curso` |
| Sem vazamento de descritor | pipes fechados no encerramento do subprocesso; suíte roda com `-W error::ResourceWarning` | `test_sem_vazamento_de_descritores` |
| Diagnóstico sem PII | `security.sanitize` remove CPF/CNPJ/PIN/blob e trunca | `test_security.SanitizeTests` |
| Nada no stdout do protocolo | todo diagnóstico vai para `stderr` | `test_stdout_so_tem_quadros` |
| Sem cache próprio de PIN | o daemon não guarda credencial: só mantém o processo do fabricante vivo | inspeção de `daemon.py` (nenhum campo de PIN) |

## 3. O que mudou em relação ao wrapper 1.x

1. **`-ac` saiu.** O Xwayland antigo subia sem controle de acesso: qualquer
   usuário local podia conectar-se ao servidor onde o PIN é digitado, ler o
   teclado e injetar eventos. Agora cada sessão tem Xauthority próprio, criado
   para ela e apagado com ela.
2. **Fim da repetição automática em dois níveis.** Antes, `run_client` tentava
   duas vezes e `handle_request` tentava mais uma; um timeout no meio podia
   resultar em duas assinaturas. Agora entrega e resposta são decididas antes de
   qualquer nova tentativa.
3. **`/tmp` deixou de ser o primeiro lugar.** O socket vivia em
   `/tmp/advbr-websigner-<uid>.sock`; agora o runtime privado vem primeiro, e o
   fallback em `/tmp` é um diretório `0700` do usuário, com dono e modo
   revalidados a cada execução.
4. **Limite de recursos.** Antes, uma thread por conexão, sem teto. Agora
   semáforo de `MAX_CLIENTS` (8) e backlog 16.
5. **Erros não matam o daemon em silêncio.** O WM instala tratador de erro X (um
   `BadWindow` fazia o Xlib chamar `exit`) e tratador de erro de E/S (o servidor
   X sumir encerra o daemon com código 3 e mensagem, em vez de `exit` mudo).

## 4. Riscos residuais (declarados, não escondidos)

- **Mesmo UID:** ver seção 1. Não há isolamento real entre processos do usuário.
- **Servidor X morto:** se o Xwayland desaparecer durante uma operação, o daemon
  encerra com código 3 e a requisição em curso fica **indeterminada**. O cliente
  recebe erro explícito e **não** repete a assinatura.
- **Componente proprietário:** o PIN, o cache e a sessão `C_Login` vivem no
  processo do fabricante. Não auditamos esse código e não podemos afirmar nada
  sobre o que ele mantém em memória além do que a documentação diz.
- **`Icu` invariante:** para o `websigner` nativo funcionar no Arch atual, a
  globalização do .NET roda em modo invariante (o ICU 78 do sistema é mais novo
  que o reconhecido pelo .NET 8 embutido). Consequência possível: formatação
  cultural de datas/números dentro do componente. Ver `docs/compatibility.md`.
- **Certisign nativo:** homologado com o usuário no controle do PIN e do
  Portal OAB em 14/12/2026; o diagnóstico valida manifesto, recursos e
  disponibilidade, mas não substitui essa operação. A Configuração padrão AET
  depende de `libaetpkss.so.3`; a opção personalizada do usuário foi preservada.
  A validação criptográfica independente da assinatura de teste ficou pendente
  porque o PDF disponível não contém assinatura incorporada.
- **`disable-in` do Brave:** depende de o p11-kit do host honrar a lista. O
  `advbrctl check-pkcs11` verifica a configuração e emite aviso separado de que
  o isolamento efetivo não foi observado; a homologação registrou processos
  Brave Origin reais sem `libaetpkss.so`/`adv-br.so`/`opensc` mapeados, sem
  autenticar pelo navegador. `doctor` não confunde configuração com observação.

## 5. Como reportar um problema

Descreva o sintoma, o comando e a saída de `advbrctl doctor --json`. **Não**
anexe log com PIN, certificado, identificação de titular ou dump de memória.

## 6. Fronteira depois da auditoria (2.0.1)

- `SO_PEERCRED` ilegível ⇒ conexão recusada nos dois lados (daemon e
  cliente; antes: aceito ou tratado como mesmo usuário).
- Administração em `ctl.sock`; o canal do navegador recusa `advbr_ctl`, e
  mensagem ambígua é erro de protocolo.
- Daemon recusa `uid 0`.
- Ambiente do componente é lista de permissão (`DISPLAY`, `XAUTHORITY`) e
  `LD_LIBRARY_PATH` só com as bibliotecas do próprio componente.
- stderr de terceiro nunca é gravado cru: leitura sanitizada, 40 linhas.

O detalhamento item a item, com causa e teste, está em
`docs/audit-remediation.md`.
