# Componentes locais do Arch

> **Nota do fork Debian:** este documento é herdado do projeto Arch e describe
> o empacotamento Arch (`prepare-arch.py`, `.SRCINFO`, versões `*-3`/`*-2`).
> No fork, o empacotamento é `packaging/debian/` com `scripts/prepare-debian.py`
> e `SHA256SUMS`; versões e dependências Debian em `docs/debian.md`.


Os três componentes são artefatos de terceiros. O Git contém receitas, manifestos e hashes, sem payloads proprietários. Os termos de redistribuição não foram encontrados. Não publique estes pacotes. O arquivo de fontes do host inclui os testes do mesmo commit.

A entrada de scripts/prepare-arch.py pode ser um diretório privado fornecido pelo usuário. O layout esperado contém safesign/libaetpkss.so, softplan/websigner, certisign/certisign e certisign/res/ com sete Glade e cert.png. O script confere todos os hashes de .SRCINFO e makepkg valida de novo. scripts/stage-vendor.sh <origem> é uma opção de importação de uma árvore local. Para atualizar, revalidar a origem, os hashes das receitas e a tabela CERTISIGN_FILES. A data da receita identifica o conjunto local, não a versão upstream.

Softplan usa /usr/lib/advbr/components/websigner/bin/websigner. O Certisign usa /usr/lib/certisign-websigner/cswebsigner com /opt/certisign-websigner apontando para esse diretório. O lançador escolhe o fornecedor antes da execução, encaminha os argumentos posicionais do Firefox e preserva stdin/stdout diretamente. Não interpreta comandos do Certisign como se fossem do Lacuna. Nenhum backend é repetido após entrega. O modo nativo exige os componentes instalados.

O SafeSign mantém os dois links de compatibilidade inclusive /pkcs11/adv-br.so até que haja evidência física de que o caminho possa ser dispensado. A configuração do módulo exclui os três nomes do Brave. Confirme o isolamento também no navegador.
