# Homologação — AdvBr WebSigner 2.1.0-rc.3

Data: 14/12/2026 · Estação: CachyOS x86_64 (`znver4`), Umbriel 1.0.0, token USB
GD StarSign CUT `1059:0017`, SafeSign `20261203-3`, host `2.1.0-5`
(`2.1.0-4` adicionou o tutorial e `2.1.0-5` removeu o backend legado e todas as
suas menções; execução 100% nativa; construção `2.1.0-5`: 275 testes OK, 6
pulados, 23,199 s; pacote `c6ffd5cb…`, fonte `01c5fd7d…`, instalado e verificado
em 14/12/2026).

Este documento separa o que foi **aprovado pelo usuário**, o que foi
**observado tecnicamente** nesta sessão e o que permanece **não verificado**.
Nenhum PIN foi solicitado ou lido; nenhum documento foi assinado pela IA.

## 0. Confirmação do usuário após o rc.3

Em 14/12/2026, depois da publicação do candidato `v2.1.0-rc.3`, o usuário
informou: **“Testei. Deu tudo certo por enquanto”** e autorizou registrar o
resultado. O relato é uma confirmação global do usuário nos testes pós-rc.3,
sem detalhamento individual de cada fluxo; por isso os itens físicos abaixo
foram atualizados para **APROVADO PELO USUÁRIO** com essa ressalva. A validação
criptográfica independente de PDF assinado permanece **NÃO VERIFICADO** porque
o arquivo disponível não contém assinatura incorporada.

## 1. Testes físicos e de operação

| Teste | Resultado | Evidência | Data | Limitações |
|---|---|---|---|---|
| Login e-SAJ com certificado | APROVADO PELO USUÁRIO | Teste físico informado pelo usuário antes desta atualização; Sem PIN lido pela IA | 14/12/2026 | Revalidação após SafeSign `20261203-3` não realizada |
| Solicitação de PIN no e-SAJ | APROVADO PELO USUÁRIO | Teste físico informado pelo usuário | 14/12/2026 | Revalidação após atualização não realizada |
| Ocultação da janela Xwayland | APROVADO PELO USUÁRIO | Teste físico informado pelo usuário; código usa `window-minimize` no Umbriel | 14/12/2026 | Revalidação visual após atualização não realizada |
| Login Gov.br com certificado e PIN | APROVADO PELO USUÁRIO | Teste físico informado pelo usuário | 14/12/2026 | Revalidação após atualização não realizada |
| Reconhecimento da Certisign | APROVADO PELO USUÁRIO | Teste físico informado pelo usuário | 14/12/2026 | — |
| Portal de Assinaturas OAB | APROVADO PELO USUÁRIO | Aprovado após ajuste manual da biblioteca; revalidado no relato global pós-rc.3; ver `certisign-safesign.md` | 14/12/2026 | Opção AET padrão versus personalizada não detalhada pelo usuário |
| Assinatura de documento de teste | APROVADO PELO USUÁRIO | Usuário confirmou assinatura bem-sucedida e relato global pós-rc.3 | 14/12/2026 | Validação criptográfica independente: ver item 5 |
| SafeSign após atualização `20261203-3` (técnico) | APROVADO | `readelf -d` SONAME `libaetpkss.so.3`; `readlink`/`samefile` dos 3 links; `ctypes.CDLL` dos dois nomes; `C_Initialize=0`, `C_GetSlotList(tokenPresent=True)=1`, `C_Finalize=0`; `pacman -Qkk` 0 alterados | 14/12/2026 | Sem login PKCS#11, PIN ou leitura de certificados |
| Ausência de certificado duplicado no Firefox | APROVADO PELO USUÁRIO | Relato global pós-rc.3 do usuário (“deu tudo certo”); não houve inspeção de dados pessoais pela IA | 14/12/2026 | Sem detalhamento item a item |
| Uso efetivo de `cswebsigner` nativo e SafeSign no Portal OAB | APROVADO PELO USUÁRIO | Relato global pós-rc.3 do usuário; apoio técnico: manifesto de sistema efetivo `/usr/bin/advbr-certisign`, extensão `websigner@certisign.com.br` 2.17.7 ativa e lançador nativo rc=0 sem comandos | 14/12/2026 | Sem detalhamento item a item nem captura de payload |
| Ausência de processo do aplicativo legado associado | APROVADO | Aplicativo legado e dados removidos em 14/12/2026; nenhum processo remanescente | 14/12/2026 | Remoção após a confirmação dos testes pós-rc.3 |
| Verificação do PDF de teste | NÃO VERIFICADO | `pdfsig -nocert -no-ocsp Teste-AdvBr-RC2.pdf`: “does not contain any signatures” (rc=2) | 14/12/2026 | O arquivo disponível não tem assinatura incorporada; nada a validar criptograficamente |
| Cancelamento de assinatura antes da confirmação | APROVADO PELO USUÁRIO | Relato global pós-rc.3 do usuário; cobertura automatizada de cancelamento/não reenvio em `lifecycle.py`/testes | 14/12/2026 | Sem detalhamento item a item |
| Remoção e reinserção física do token | APROVADO PELO USUÁRIO | Relato global pós-rc.3 do usuário; apoio técnico: `lsusb` `1059:0017` e `C_GetSlotList` = 1 token | 14/12/2026 | Sem detalhamento item a item |
| Suspensão e retomada do sistema | APROVADO PELO USUÁRIO | Relato global pós-rc.3 do usuário | 14/12/2026 | Sem detalhamento item a item |
| Isolamento efetivo do Brave Origin | APROVADO COM RESSALVAS | 13 processos reais de `brave-origin` em execução; nenhum mapa em `/proc/<pid>/maps` com `libaetpkss`, `adv-br.so` ou `opensc`; processo principal só mapeia `p11-kit-trust.so`; módulo p11-kit exclui `brave`, `brave-browser`, `brave-origin` | 14/12/2026 | Não houve autenticação nem tentativa forçada de leitura de smartcard pelo Brave |
| Encerramento do daemon após fechamento normal do Firefox | APROVADO PELO USUÁRIO | Relato global pós-rc.3 do usuário; testes automatizados cobrem `ADVBR_NO_FIREFOX_GRACE` e encerramento | 14/12/2026 | Sem detalhamento item a item |

## 2. Testes técnicos executados nesta sessão

| Verificação | Resultado | Evidência |
|---|---|---|
| Suíte 2.1.0-rc.3 | APROVADO | 276 testes, 6 pulados (Xwayland ausente na sessão de teste), 23,074 s e 23,192 s; também 276 testes no `check()` do `makepkg` em 23,136 s; sem `ResourceWarning` |
| Suíte 2.1.0-rc.5 (sem backend legado) | APROVADO | 275 testes, 6 pulados, 23,199 s no `check()` do `makepkg`; um teste do backend legado removido junto com o código correspondente |
| `compileall` / `bash -n` / ShellCheck / `systemd-analyze` | APROVADO | Todos retornaram 0 |
| `pacman -Qkk` cinco pacotes | APROVADO | 65 + 17 + 15 + 28 + 5 arquivos, 0 alterados |
| `advbrctl check-native` | APROVADO COM RESSALVAS | Host, manifestos, recursos, ELF, SONAME, links 3/3 e backend OK; `firefox` aviso (fechado); integração funcional e teste físico `--` |
| `advbrctl check-browser` | APROVADO COM RESSALVAS | Manifestos de sistema efetivos; extensões Softplan 2.18.4 e Certisign 2.17.7 ativas; Firefox fechado gera aviso |
| `advbrctl check-packages` | APROVADO | Dono `advbr-safesign` para 5 caminhos, incluindo `libaetpkss.so.3`, sem arquivos sem dono |
| `advbrctl check-pkcs11` / `check-isolation` | APROVADO COM RESSALVAS | 2 definições p11-kit, 1 ativa; sem duplicidade; dependências OK; isolamento Brave apenas configuração + aviso separado de não observado |
| Soname/SafeSign `ctypes` | APROVADO | Ver item 1 da tabela anterior |
| Softplan nativo `getVersion` pós-atualização | APROVADO | 313,3 ms (1ª), 236,4 ms e 231,1 ms; resposta `2.15.0`; sem PIN/token |
| Certisign lançador nativo | APROVADO COM RESSALVAS | Partida e saída rc=0 sem enviar comandos; protocolo real de assinatura não exercitado |
| Remoção do aplicativo legado | APROVADO | Aplicativo, runtimes, dados, wrappers locais, manifesto local antigo e módulo p11-kit de usuário removidos; backend de execução exclusivamente nativo | 14/12/2026 | Executado após a confirmação do usuário |
| Cofre de migração | APROVADO | `/var/lib/advbr-migration/20261214T164954-v1no193b` `0700` root, `journal.json` estado `aplicado`, backups `0600`, hashes conferidos |
| Validação de conjuntos aprovados / rollback | APROVADO COM RESSALVAS | `verify-package-set.py --installed` → conjunto `rc3-2.1.0-3`; cenários unitários de parcial/interrupção/rollback; ciclo em overlay descartável (seção 3) |
| Ciclo de instalação/atualização/reversão | APROVADO COM RESSALVAS | Overlay descartável sobre base do host: instalação limpa 2.1.0-3; 2.0.0-4 → migração → rollback; 2.0.1-2 → 2.1.0-3; 2.1.0-2 → SafeSign 3 → 2.1.0-3; conflito posterior recusado; sem backend legado/`.var/app` no backend nativo. Não foi chroot Arch puro |
| Suite 2.0.1-rc.3 | APROVADO | 214 testes, 6 pulados, 22,682 s e 22,715 s no `check()` do `makepkg`; pacote `2.0.1-3` construído |

## 3. Limites do ciclo em ambiente descartável

O ciclo foi executado em um diretório temporário com `overlayfs` sobre `/usr`,
`/etc`, `/opt`, `/pkcs11` e `/var/lib/pacman`, com `/var/lib/advbr-migration`
temporário; a base de bibliotecas e o banco de dependências foram os da
estação CachyOS. Não é um chroot Arch Linux puro nem uma instalação com
dependências baixadas do zero. Os snapshots automáticos criados pelo hook do
pacman durante esse ensaio foram removidos ao final; o estado real da estação
foi conferido depois (`pacman -Qkk` 0 alterados nos cinco pacotes).

## 3.1. Limpeza final da versão legada (14/12/2026)

A pedido do usuário, após a confirmação dos testes pós-rc.3, foram removidos o
aplicativo legado instalado, seus runtimes, dados em `~/.var/app`, wrappers em
`~/.local/bin`, manifesto local antigo em `~/.mozilla/native-messaging-hosts`,
módulo p11-kit de usuário antigo e remotos locais do gerenciador. O projeto
também deixou de oferecer o backend legado: a execução é exclusivamente nativa.
A instalação foi conferida novamente por `advbrctl check-native`,
`check-browser`, `check-pkcs11` e `check-packages`.

## 4. Instruções curtas de participação humana (pendentes)

1. Confirmado pelo usuário no relato global pós-rc.3: uso no Firefox/Portal OAB
   com o token via Certisign; a opção personalizada anterior segue preservada.
2. Faça uma assinatura de teste e disponibilize o PDF assinado para `pdfsig`.
3. Em uma assinatura de teste, cancele antes da confirmação e confirme que não
   houve reenvio.
4. Remova e reinsira o token sem reiniciar e repita um `getVersion`/consulta;
   depois teste suspensão/retomada quando puder.
5. Feche o Firefox normalmente e confirme que o daemon encerra sem processos
   órfãos.
