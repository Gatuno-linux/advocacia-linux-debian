> Histórico até RC1. Para o RC2 consulte [RC2.md](RC2.md), [components.md](components.md) e [migration.md](migration.md).

# Solução de problemas

Diagnóstico primeiro, sempre. `advbrctl` não pede PIN, não abre interface e não
altera nada:

```bash
advbrctl doctor                 # visão completa
advbrctl doctor --json          # para anexar em relato
advbrctl status                 # se o daemon estiver no ar
advbrctl check-pcsc             # leitor e serviço PC/SC
advbrctl check-pkcs11           # módulos e dependências do SafeSign
advbrctl check-browser          # manifestos e Firefox
advbrctl check-signer           # componentes e backend escolhido
```

Códigos de saída: `0` ok (aviso não reprova), `1` problema, `2` uso incorreto,
`3` não aplicável.

## Sintomas

### "O assinador não respondeu" no navegador

```bash
advbrctl check-browser          # manifesto existe? caminho executável?
printf '\x18\x00\x00\x00{"command":"getVersion"}' | ~/.local/bin/advbr-websigner | od -c
```

A última linha deve imprimir um quadro começando com o tamanho e
`{"version":…}`. Se imprimir nada, o daemon não respondeu: `advbrctl status`.
Se imprimir um erro com `advbr_indeterminate`, houve entrega sem resposta — veja
o log:

```bash
ADVBR_LOG_FILE=1 ADVBR_LOG_LEVEL=debug advbrctl status
tail -40 ~/.local/state/advbr-websigner/log/advbr-websigner.log
```

### Lista de certificados vazia, mas o PIN é pedido

O assinador abriu, conversou, e não achou driver. É o sintoma clássico de
p11-kit sem módulo:

```bash
p11-kit list-modules | grep -c advbr      # precisa ser 1
advbrctl check-pkcs11
```

Se aparecer `2`, há módulo duplicado (módulo legado + módulo nativo). Mantenha
um só.

### Janela do PIN não aparece

```bash
advbrctl status | grep display           # qual :7x
ps -eo args | grep '[X]wayland :7'       # o servidor está no ar?
env -u LD_LIBRARY_PATH DISPLAY=:7x XAUTHORITY=/run/user/$(id -u)/advbr-websigner-$(id -u)/Xauthority-7x xprop -root 2>&1 | head -2
```

Conexão recusada com "Authorization required" **sem** o `XAUTHORITY` correto é o
comportamento esperado (é o que substituiu o `-ac`).

Janela aparece mas fica vazia: confira a regra de janela do Umbriel
(`integrations/umbriel/window-rule.toml`). Sem `default_floating`, ela entra em
mosaico e a área de desenho fica espremida.

### Xwayland não sobe

`advbrctl status` mostra o erro; causas comuns:

- todos os displays `:70`–`:79` ocupados → o daemon recusa em vez de reaproveitar
  (é intencional). Veja quem está usando: `ls -l /tmp/.X11-unix/`;
- `WAYLAND_DISPLAY` não está no ambiente (processo iniciado fora da sessão
  gráfica). Rode pelo Firefox ou por um terminal da sessão;
- `/tmp/.X11-unix` sem permissão.

Também é possível rodar sem X dedicado: `ADVBR_UI_MODE=direct` (o componente
desenha no compositor) ou `off` (comandos com UI falham com erro explícito).

### Daemon antigo preso, socket fantasma

```bash
ls -l /run/user/$(id -u)/advbr-websigner-$(id -u)/
pgrep -af 'advbr-websigner --daemon'
```

Encerrar de forma controlada (mesma via do sinal, sem matar no meio de operação):

```bash
python3 - <<'PY'
import json, socket, struct, os
p = f"/run/user/{os.getuid()}/advbr-websigner-{os.getuid()}/s.sock"
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(5); s.connect(p)
b = json.dumps({"advbr_ctl": "shutdown"}).encode()
s.sendall(struct.pack("<I", len(b)) + b); print(s.recv(64)); s.close()
PY
```

Se o socket existir e não houver daemon, o próximo comando do navegador limpa e
recria. `advbrctl doctor` avisa sobre socket obsoleto.

### `Couldn't find a valid ICU package`

Só aparece se `ADVBR_DOTNET_GLOBALIZATION_INVARIANT=0` estiver definido. O ICU 78
do Arch é mais novo que o reconhecido pelo .NET 8 embutido no `websigner`.
Volte ao padrão (`1`) ou instale um ICU compatível. Ver
`docs/compatibility.md §2`.

### Certisign não responde / lista de certificados vazia no Portal OAB

Confira primeiro o diagnóstico que detecta o problema antes da autenticação:

```bash
advbrctl check-browser        # extensão websigner@certisign.com.br ativa?
advbrctl check-native         # SONAME libaetpkss.so.3 e links do SafeSign
advbrctl check-pkcs11         # módulo único, dependências e identidade do driver
```

Se a extensão Certisign estiver configurada para *Dispositivos SafeSign AET*,
o pacote `advbr-safesign 20261203-3` precisa fornecer
`/usr/lib/libaetpkss.so.3`. A alternativa personalizada que aponta para
`/usr/lib/advbr/safesign/libaetpkss.so` também é suportada; não habilite
simultaneamente as duas opções para o mesmo driver. Se o perfil do Firefox não
for identificado, `check-browser` mostra **situação desconhecida** em vez de
aprovar.

### Firefox demora para abrir a tela de login

O primeiro comando paga a subida do daemon e, se houver UI, do Xwayland e do
assinador. Medições em `docs/benchmarks.md`. Os seguintes reaproveitam tudo.

## Coisas que **não** se faz para "resolver"

- matar o assinador entre comandos (destrói o cache de PIN — é o problema que o
  projeto resolve);
- rodar o daemon como root;
- voltar `-ac` no Xwayland;
- registrar driver duplicado no p11-kit;
- ampliar `allowed_extensions` do manifesto "para ver se funciona".

### `advbrctl` responde "canal administrativo indisponível"

O `advbrctl` fala com `<runtime>/ctl.sock`, e o Firefox fala com `s.sock`/
`c.sock`. Se o daemon no ar for anterior à 2.0.1, não existe `ctl.sock`:

```bash
ls -l "$XDG_RUNTIME_DIR"/advbr-websigner-*/            # s.sock  c.sock  ctl.sock
advbrctl status                                        # mostra o socket administrativo
```

Deixe o daemon encerrar por inatividade (`ADVBR_IDLE_TIMEOUT`, 600 s) ou feche o
Firefox e espere a carência de 5 s. **Não** substitua `ctl.sock` por `s.sock`:
o canal do navegador recusa controle de propósito.

### Aviso de que o daemon não sobe como root

`advbrctl --daemon` e o lançador recusam `uid 0`. É intencional: componente
proprietário com UI e PIN não roda como root. Use o usuário da sessão gráfica.
