# Transição para os pacotes nativos

1. Valide as cinco receitas em ambiente descartável e preserve os pacotes
   anteriores. Feche o Firefox e aguarde os daemons saírem. Mantenha o AdvBr e
   seus dados.
2. Instale o host candidato (`advbr-websigner 2.1.0-3`) no ambiente de ensaio.
   O host antigo não possui o novo comando. Inspecione `advbrctl migrate` e
   compare hashes e proprietários. Resolva conflitos de pacotes antes de
   continuar.
3. Quando os arquivos antigos não têm dono, `sudo /usr/bin/advbrctl migrate
   --apply` prepara cópias em `/var/lib/advbr-migration`, grava o plano completo
   e então retira os alvos. Guarde o caminho exato impresso. Se houver
   interrupção, confira `journal.json` e siga `rollback.md`.
4. Instale os componentes e o metapacote juntos por `pacman -U` com caminhos
   exatos dos artefatos verificados. Para a revisão atual: SafeSign
   `20261203-3` (com `libaetpkss.so.3`), Softplan `20261203-2`, Certisign
   `20261203-2` e metapacote `advbr-native 1-3`. Confirme os donos dos cinco
   caminhos do SafeSign com `advbrctl check-packages`; o link
   `/pkcs11/adv-br.so` permanece por compatibilidade.
5. Como usuário da sessão, rode `scripts/firefox-native.py` sem argumentos. O
   modo `--apply` guarda os manifestos locais conhecidos com sufixo
   `.rc2-backup` e libera os manifestos de sistema. Não substitui arquivos
   personalizados ou cópias anteriores.
6. Confira `advbrctl check-native`, `advbrctl doctor`, `advbrctl check-browser`
   e `advbrctl check-pkcs11`. Reabra o Firefox. Confira cada extensão com
   participação do titular, foco e encerramento. Não use documentos reais para
   diagnóstico. Verifique o Brave separadamente.
7. Para atualizar apenas o SafeSign de `20261203-2` para `20261203-3`, use
   `sudo pacman -U` do artefato aprovado do SafeSign. O script
   `scripts/verify-package-set.py --manifest ... --installed` aceita os
   conjuntos explicitamente aprovados (base RC2 e RC2 com SafeSign 3), recusa
   versões arbitrárias/misturas e confere integridade e origem local. O
   procedimento de reversão está em `rollback.md`.
