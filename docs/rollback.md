# Reversão

Feche o navegador e espere a conclusão das operações sensíveis. Execute
`scripts/firefox-native.py --restore` como usuário se tiver aplicado a transição
dos manifestos locais. Verifique se os destinos anteriores existem. Se um
arquivo mudou, preserve-o e investigue o conflito.

Antes de restaurar o cofre, remova por `pacman` somente os componentes novos e o
metapacote do ensaio. Mantenha o host candidato até concluir a recuperação. Use
`sudo /usr/bin/advbrctl migrate --rollback=/var/lib/advbr-migration/IDENTIFICADOR`
com o caminho preciso da transação. Não há seleção automática do último cofre.
Cópia inválida, destino modificado, alteração posterior ou propriedade de pacote
impedem a operação. A reversão aceita um registro `preparado` cujo processo foi
interrompido após a primeira remoção.

## Validação de conjuntos aprovados

A reversão não usa listas fixas de uma única revisão. O projeto mantém
`src/advbr_websigner/package_sets.py` e o utilitário
`scripts/verify-package-set.py` (Python stdlib, sem caminho pessoal). O
manifesto de artefatos locais `dist/rc2/approved-sets.json` declara os conjuntos
aprovados:

- `rc2-2.1.0-2`: host `2.1.0-2`, SafeSign `20261203-2`, Softplan/Certisign
  `20261203-2`, metapacote `1-2`;
- `rc2-2.1.0-2-safesign3`: o mesmo conjunto com SafeSign `20261203-3`
  (`libaetpkss.so.3`);
- `rollback_host`: `advbr-websigner 2.0.0-4`.

Para conferir os artefatos e o estado instalado:

```bash
python3 -I scripts/verify-package-set.py --manifest dist/rc2/approved-sets.json
python3 -I scripts/verify-package-set.py --manifest dist/rc2/approved-sets.json --installed
```

O utilitário confere SHA-256, metadados `pacman -Qip`, identidade instalada
(`pacman -Qi`) e integridade (`pacman -Qkk`). Subconjuntos só são aceitos se
pertencerem integralmente a um conjunto aprovado — situação de instalação
parcial/interrompida — e nunca misturas de revisões ou versões arbitrárias. O
roteiro de homologação `advbr-rc2.py` foi atualizado para usar o módulo; a cópia
anterior foi preservada em `advbr-rc2.py.orig`.

Depois de restaurar o cofre, reinstale o pacote anterior do host
(`advbr-websigner 2.0.0-4`) por `pacman -U` do artefato com hash aprovado e
confira a resolução efetiva no Firefox. O comando `reapply.sh --rollback` só
trata a instalação de usuário. A opção adicional `--manifest` é necessária para
substituir explicitamente o destino do navegador se ele for outro.

Foram testados em isolamento: conjunto antigo completo, conjunto com SafeSign
`20261203-3`, atualização parcial somente do SafeSign, subconjunto de falha
intermediária, versão arbitrária recusada, mistura recusada, hash divergente
recusado, link simbólico de artefato recusado e metadado instalado divergente
recusado. Nenhum rollback real da estação foi executado.
