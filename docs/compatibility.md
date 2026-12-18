> Histórico até RC1. Para o RC2 consulte [RC2.md](RC2.md), [components.md](components.md) e [migration.md](migration.md).

# Compatibilidade: componentes, ABI, licenças e bloqueios

> Levantado com `file`, `readelf`, `objdump`, `ldconfig -p`, `strings` e
> execução controlada de `getVersion` (comando sem token, sem PIN, sem
> interface). Ambiente: CachyOS, kernel `7.3.7-2-cachyos`, glibc `2.44`,
> Xwayland `24.1.15`, p11-kit `0.26.6`, pcsclite `2.5.5-1.1`, ccid `1.8.4-1.1`,
> Firefox `162.0-1`, Umbriel `1.0.0`, Noctalia `5.7.0`.

## 1. Matriz de componentes

| Componente | Versão | Origem | Como é obtido | Redistribuível por este projeto? |
|---|---|---|---|---|
| Softplan/Lacuna WebPKI (`websigner`) | 2.15.0 | fabricante | instalador dentro do aplicativo AdvBr | **não** |
| Certisign Web Signer (`certisign`) | — | fabricante | instalador dentro do aplicativo AdvBr | **não** |
| SafeSign (`libaetpkss.so`) | SONAME `libaetpkss.so.3` | A.E.T. Europe B.V. | instalador dentro do aplicativo AdvBr | **não** |
| p11-kit | 0.26.6-1.1 | Arch | `pacman` | n/a |
| pcscd / CCID | 2.5.5-1.1 / 1.8.4-1.1 | Arch | `pacman` | n/a |
| Xwayland | 24.1.15-1.1 | Arch | `pacman` | n/a |
| Umbriel | 1.0.0 | Arch (local) | `pacman` | n/a |

## 2. Requisitos de ABI, medidos

### `libaetpkss.so` (SafeSign)

```
ELF 64-bit LSB shared object, x86-64, stripped, SONAME libaetpkss.so.3
DT_NEEDED: libgdbm_compat.so.4 libcrypto.so.3 libpcsclite.so.1
           libstdc++.so.6 libgcc_s.so.1 libc.so.6
maior versão de glibc exigida: GLIBC_2.38
```

| Dependência | Presente no host | Pacote |
|---|---|---|
| `libgdbm_compat.so.4` | sim | `gdbm 1.26-2.1` |
| `libcrypto.so.3` | sim (openssl 4.1.1 ainda instala `libcrypto.so.3` ao lado de `.so.4`) | `openssl 4.1.1-1.1` |
| `libpcsclite.so.1` | sim | `pcsclite 2.5.5-1.1` |
| `libstdc++.so.6`, `libgcc_s.so.1`, `libc.so.6` | sim | base |

**Conclusão:** a biblioteca roda nativamente; basta configurar
`module: /caminho/libaetpkss.so` (`integrations/pkcs11/advbr-safesign.module`).
`advbrctl check-pkcs11` verifica exatamente essa resolução, sem executar o
binário.

### `websigner` (Softplan/Lacuna)

```
ELF 64-bit LSB pie executable, stripped, 141 406 213 bytes
RUNPATH: $ORIGIN/netcoredeps        (diretório inexistente)
DT_NEEDED: libpthread libdl libz libm librt libgcc_s libstdc++ libc ld-linux
glibc exigida: até GLIBC_2.16        → sem exigência exótica
.NET embutido: Microsoft.NETCore.App 8.0.x (bundle single-file)
```

Duas pendências reais, ambas resolvidas e verificadas:

1. **Extração do bundle.** Sem `DOTNET_BUNDLE_EXTRACT_BASE_DIR` gravável o
   binário aborta com "a read-write cache directory couldn't be created". O
   backend cria `$XDG_RUNTIME_DIR/advbr-websigner-<uid>/dotnet-extract` (`0700`).
2. **ICU.** O Arch traz `icu 78.3`; o .NET 8 embutido não reconhece essa versão e
   aborta:
   ```
   Process terminated. Couldn't find a valid ICU package installed on the system.
   … exit code 134
   ```
   `CLR_ICU_VERSION_OVERRIDE=78` **não** resolve (testado). Com
   `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` o binário responde:
   ```
   {"success":true,"response":"2.15.0","exception":null,"requestId":null,…}
   ```
   Isso é aplicado por `backend.dotnet_environment()` e pode ser desligado com
   `ADVBR_DOTNET_GLOBALIZATION_INVARIANT=0` (nesse caso instale um ICU
   compatível e ajuste `LD_LIBRARY_PATH`).

   **Consequência declarada:** globalização invariante afeta formatação cultural
   dentro do componente. O protocolo é JSON/ASCII e a versão responde
   corretamente; a diferença fica listada como limitação.

### `certisign` (Certisign Web Signer)

```
ELF 64-bit LSB executable, not stripped, 1 894 478 bytes
DT_NEEDED: libdl libgtk-3 libgobject-2.0 libglib-2.0 libc
glibc exigida: até GLIBC_2.14
caminhos fixos: /opt/certisign-websigner/res/{pin,auth,p12import,dir_chooser,
                file_chooser,set_password,successbox}.glade
estado próprio: $HOME/.certisign-websigner/
símbolos: command_parse, command_execute, command_run (JSON via jansson)
```

**Bloqueio verificado, com evidência:** com qualquer uma das nove mensagens
sintéticas testadas (`{"command":"getVersion"}` e variantes com `requestId`,
`parameters`, `streamId`), o binário **encerra com código 1 e sem resposta**.
Com `stdin` vazio ou `--help`, encerra com 0 — ou seja, ele lê o quadro e
rejeita o conteúdo. Sob `gdb`, o `command_parse` **segfalha** em
`strdup(json_string_value(...))` com ponteiro nulo, o que mostra que o parser
exige campos de texto que não estão no mínimo sintético.

O que **não** foi determinado: a lista exata de campos que a extensão real envia.
Isso exigiria capturar tráfego da extensão real — fora do escopo desta etapa
(não se intercepta comunicação com o token sem necessidade).

**Consequência prática:**

- o Certisign é executado pelo backend nativo com os argumentos repassados pelo
  Firefox; a validação de execução foi feita com o componente empacotado
  (`advbr-certisign`);
- `/opt/certisign-websigner/res` é pré-requisito do caminho nativo e é fornecido
  pelo pacote `advbr-certisign`;
- falhas de configuração/recurso são explícitas, nunca silenciosas.

## 3. Licenças e redistribuição

| Item | Situação |
|---|---|
| código deste projeto | **indeterminada** — ver `NOTICE` |
| aplicativo AdvBr (contêiner) | GPL-3.0-only |
| SafeSign, Softplan/Lacuna, Certisign | termos dos fabricantes; obtidos pelo instalador oficial |
| binários no Git | **nenhum** — `.gitignore` bloqueia `*.so`, `*.dll`, `components/` |

O pacote Arch do host não inclui componente proprietário. As receitas locais
de componente empacotam cópias obtidas pelo instalador oficial, fora do Git.

## 4. Verificações de compatibilidade já feitas (com resultado)

| Verificação | Resultado |
|---|---|
| `libaetpkss.so` resolve todas as `DT_NEEDED` no host | **sim** (`advbrctl check-pkcs11`) |
| `p11-kit list-modules` enxerga o SafeSign (módulo de sistema) | **sim** |
| Xwayland sobe com `-auth` e recusa conexão sem cookie | **sim** (teste ao vivo) |
| Mini-WM ajusta cliente 800x600 para 340x170 | **sim** (teste ao vivo) |
| Umbriel expõe a janela do Xwayland e permite esconder/mostrar | **sim** (medido nesta sessão) |
| `websigner` nativo responde `getVersion` | **sim**, 2.15.0 |
| `websigner` nativo responde `getInfo` sem os parâmetros da extensão | **não** — o componente devolve NullReferenceException; é comportamento dele com mensagem incompleta, não defeito do wrapper |
| `certisign` nativo responde a mensagem sintética | **não** — ver seção 2 |
| Assinatura real, autenticação e-SAJ, login OAB | **não verificados** — exigem o usuário e o token |

## 5. Pacotes nos repositórios Arch/AUR

| Necessidade | Onde está |
|---|---|
| `python` (>= 3.9) | `extra` |
| `xorg-xwayland` | `extra` |
| `pcsclite`, `ccid` | `extra` |
| `p11-kit` | `extra` |
| `xorg-xauth` | `extra` (opcional: só para contraprova) |
| SafeSign, Softplan, Certisign | **não existem** em repositório oficial nem AUR; vêm do fabricante |

Nenhum pacote de terceiro foi instalado por este trabalho além das dependências
de desenvolvimento já presentes.

## Componentes nativos (2.1.0)

| Componente | Origem nativa | Dependências verificadas | Verificação de execução |
|---|---|---|---|
| SafeSign `libaetpkss.so` | `advbr-safesign` → `/usr/lib/advbr/safesign/` | `gdbm`, `openssl-3`, `pcsclite`, `gcc-libs` (`ldd` + `pacman -Qo` do `libcrypto.so.3`) | carga pelo p11-kit **não** exercitada com token real nesta rodada |
| Softplan Web Signer | `advbr-softplan` → `/usr/lib/advbr/components/websigner/bin/` | `glibc`, `zlib`, `gcc-libs` | `getVersion` nativo verificado na etapa anterior (2.0.0) |
| Certisign Web Signer | `advbr-certisign` → `/usr/lib/certisign-websigner/` + link `/opt` | `glibc`, `gtk3` | **NÃO VERIFICADO**: inicialização com UI e PIN exigem o usuário |

O Certisign tem caminho fixo `/opt/certisign-websigner/res/*.glade` comprovado
com `strings`; o pacote respeita o caminho por link, sem alterar o binário.
