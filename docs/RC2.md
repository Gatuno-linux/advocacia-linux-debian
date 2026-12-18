# Correções RC2

O pacote Arch usa pkgrel 2 para distinguir estes artefatos dos primeiros candidatos, que já usavam pkgrel 1.
A tag Git identifica o candidato exato. Não publicar um pacote final com a mesma revisão.

O daemon revalida cancelamento, prazo e conexão após a preparação e antes do primeiro byte. Depois de envio incerto não repete operações sensíveis. O limite de saída é aplicado antes da leitura do corpo. Cada componente tem controle separado. O servidor X é responsável pelos próprios locks e sockets. O arquivo de reserva permanece estável entre sessões e a reserva é liberada por flock.

Para reverter a cópia local com troca explícita do manifesto use reapply.sh --rollback --manifest após conferir o destino. Sem --manifest o comando retorna erro se o Firefox continuar usando outro destino. Essa operação não desinstala o pacote de sistema.

Testar com scripts/run-tests.sh em sessão de usuário. Não confundir sucesso da suíte com autenticação física.

Na 2.1.0 o pacote Certisign instala o manifesto de sistema e o lançador direto. O diagnóstico verifica o destino efetivo e as extensões. O cofre de migração registra os quatro caminhos antes da retirada dos originais. Não distribua os binários de terceiros. Veja migration.md e rollback.md.
