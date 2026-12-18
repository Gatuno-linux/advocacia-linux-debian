# Segurança operacional

> O modelo de ameaças completo está em `SECURITY.md`. Aqui ficam os comandos de
> verificação e o que cada um deve mostrar.

## 1. Verificação de permissões

```bash
RT="/run/user/$(id -u)/advbr-websigner-$(id -u)"
stat -c '%a %U %n' "$RT" "$RT/s.sock" "$RT/Xauthority-"* 2>/dev/null
```

Esperado: `700` no diretório do usuário; `600` no socket e nos Xauthority.
Se o socket aparecer com `660`/`666`, há instalação antiga em vigor — pare e
investigue antes de usar.

Automatizado: `advbrctl doctor` reprova runtime com bit de grupo/outros.

## 2. Verificação do controle de acesso X11

```bash
D=$(ps -eo args | sed -n 's/.*Xwayland \(:7[0-9]\).*/\1/p' | head -1)
XA="$RT/Xauthority-${D#:}"
xprop -display "$D" -root >/dev/null 2>&1 && echo "SEM cookie passou (errado)" || echo "sem cookie: recusado (certo)"
XAUTHORITY="$XA" xprop -display "$D" -root >/dev/null && echo "com cookie: ok"
```

O primeiro comando **deve** falhar com recusa; o segundo deve funcionar. Se o
primeiro funcionar, o servidor está sem controle de acesso: encerre a sessão
(`advbrctl` → não há stop público; use o procedimento em
`docs/troubleshooting.md`) e apure.

Teste automatizado equivalente: `tests/integration/test_xwayland_live.py`,
`test_sem_cookie_recusado`.

## 3. Verificação de entrega única (o risco de assinatura dupla)

O comportamento esperado, verificado por teste: um comando **não idempotente**
cuja resposta não chega é entregue **uma** vez e o cliente recebe erro.

```bash
cd ~/Projects/advbr-websigner
cd tests && PYTHONPATH=../src python3 -B -m unittest unit.test_daemon.SingleExecutionTests -v
```

Se algum dia alguém reintroduzir repetição, `test_assinatura_sem_resposta_executa_uma_vez`
e `test_assinatura_sem_resposta_executa_uma_vez` (integração) falham.

## 4. Verificação de que nada sensível vai para log

```bash
grep -RniE 'pin=|senha|password|BEGIN .*PRIVATE|\b[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}\b' \
  ~/.local/state/advbr-websigner/log/ 2>/dev/null
```

Esperado: nada. O `sanitize` remove CPF/CNPJ/PIN/blob antes de escrever, e o log
de arquivo é opt-in (`ADVBR_LOG_FILE=1`).

## 5. Isolamento do Brave Origin

```bash
grep -l 'disable-in.*brave' ~/.config/pkcs11/modules/*.module
grep -c 'brave' ~/.config/pkcs11/modules/*.module
```

Deve haver pelo menos um módulo com `brave`/`brave-origin` em `disable-in`.
`advbrctl check-pkcs11` reprova se nenhum módulo excluir o Brave.

## 6. O que o daemon **não** guarda

Inspeção direta do código: nenhum campo de PIN, nenhum cache de credencial,
nenhum arquivo temporário com dado de assinatura. O que ele mantém é o
**processo** do fabricante vivo — o cache é do fabricante, em memória dele, e
morre quando o processo morre (idle, saída do Firefox, erro, ou `shutdown`).

```bash
grep -nE 'pin|senha|password' ~/Projects/advbr-websigner/src/advbr_websigner/*.py \
  | grep -v sanitize
```

Esperado: nenhuma ocorrência fora do sanitizador e dos textos de ajuda.

## 7. Encerramento previsível

```bash
# com uma operação em curso (UI/simulada), o encerramento espera:
cd ~/Projects/advbr-websigner/tests && PYTHONPATH=../src \
  python3 -B -m unittest unit.test_daemon.LifecycleTests.test_encerramento_espera_requisicao_em_curso
```

O daemon espera até `SHUTDOWN_WAIT` (15 s) pela requisição em curso antes de
derrubar qualquer processo. Foi um defeito real encontrado durante este
trabalho: o watchdog acordava com o próprio `stop_event` e matava o assinador no
meio de uma operação.

## 8. Fronteiras endurecidas na 2.0.1

1. **Credencial de par é obrigatória.** Se `SO_PEERCRED` não puder ser lido, a
   conexão é recusada. Antes, a ausência da informação era tratada como "sem
   restrição" — o que transformava uma falha de plataforma em porta aberta.
2. **Administração saiu do canal do navegador.** `advbr_ctl` só é aceito em
   `ctl.sock`; mensagem ambígua (`command` + `advbr_ctl`) é erro de protocolo.
   Consequência prática: uma página web não consegue encerrar o daemon nem
   trocar configuração, mesmo que consiga falar com o host de Native Messaging.
3. **Componente validado antes de derivar caminho.** `paths.validate_component`
   aceita só `websigner` e `certisign`; nenhum nome vindo de mensagem vira
   componente de socket, trava ou diretório.
4. **Sem root.** O daemon recusa `geteuid() == 0`; `ADVBR_ALLOW_ROOT_DAEMON`
   existe apenas para a suíte de testes.
5. **Ambiente do filho é lista de permissão.** De `display_env` só passam
   `DISPLAY` e `XAUTHORITY`; `LD_LIBRARY_PATH` contém apenas as bibliotecas do
   próprio componente — não a união dos três assinadores.

Limite declarado: dois processos do **mesmo UID** continuam podendo se
conectar, porque `SO_PEERCRED` distingue UID, não intenção. O que os separa é a
permissão `0600` do socket e o diretório `0700`. Isolamento entre processos do
mesmo usuário exigiria MAC (SELinux/AppArmor) e está fora do escopo.
