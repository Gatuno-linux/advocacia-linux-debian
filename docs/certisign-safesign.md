# Certisign WebSigner e SafeSign

> **Nota do fork Debian:** documento herdado do projeto Arch; as versões de
> pacote citadas (ex.: `advbr-safesign 20261203-3`) são as do empacotamento
> Arch. No fork Debian o pacote é `advbr-safesign 20261203-1` (Debian 13+/
> Ubuntu 24.04+; ver `docs/debian.md` §6). Os caminhos de driver e o
> procedimento de configuração são os mesmos.


A extensão **Certisign WebSigner 2.17.7** tem duas formas de localizar o
SafeSign:

1. **Configuração padrão (recomendada):** em *Certisign WebSigner → Cripto
   Dispositivos → Dispositivos SafeSign AET*, deixar o campo personalizado
   vazio. A extensão procura o SONAME `libaetpkss.so.3`; o pacote
   `advbr-safesign 20261203-3` fornece
   `/usr/lib/libaetpkss.so.3 -> advbr/safesign/libaetpkss.so`, com o mesmo
   inode da biblioteca principal.
2. **Alternativa personalizada já comprovada pelo usuário:** em
   *Opções personalizadas*, apontar explicitamente para
   `/usr/lib/advbr/safesign/libaetpkss.so` (ou `libaetpkss.so`). A configuração
   personalizada existente foi preservada durante a atualização e continua
   válida.

Não habilite simultaneamente a opção AET e a personalizada apontando para o
mesmo driver se houver risco de carregamento duplicado; escolha uma via por
perfil de teste. O diagnóstico `advbrctl check-native` falha se o link SONAME
faltar, estiver quebrado, apontar para outro driver ou se o ELF declarar SONAME
diferente de `libaetpkss.so.3`.

O pacote `advbr-safesign 20261203-3` instala:

```text
/usr/lib/advbr/safesign/libaetpkss.so      (arquivo, SONAME libaetpkss.so.3)
/usr/lib/libaetpkss.so       -> advbr/safesign/libaetpkss.so
/usr/lib/libaetpkss.so.3     -> advbr/safesign/libaetpkss.so
/pkcs11/adv-br.so            -> ../usr/lib/advbr/safesign/libaetpkss.so
/etc/pkcs11/modules/advbr-safesign.module
```

O módulo p11-kit permanece único e ativo no sistema; os três links são apenas
nomes de compatibilidade para o mesmo inode e não contam como módulos
duplicados. A configuração exclui `brave`, `brave-browser` e `brave-origin`.
A observação efetiva no processo do Brave é separada da validação de
configuração em `advbrctl check-isolation`.
