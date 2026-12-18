"""advbr-websigner — ponte Native Messaging para os assinadores digitais AdvBr.

Implementação nativa para Arch Linux/CachyOS. Apenas biblioteca padrão do
Python 3 (>= 3.9).

O pacote é dividido por responsabilidade:

    framing     protocolo de enquadramento (4 bytes LE + corpo)
    protocol    contrato de comandos do assinador (idempotência, erro)
    paths       resolução XDG e diretório de runtime privado
    security    umask, permissões, SO_PEERCRED, sanitização de diagnóstico
    diag        diagnóstico sanitizado (stderr e arquivo de estado)
    compositor  detecção de capacidades e controle de janela (Umbriel)
    xwm         gerenciador de janelas mínimo no Xwayland dedicado
    display     alocação de display e ciclo de vida do Xwayland com Xauthority
    backend     execução do componente assinador nativo
    daemon      servidor de socket, limites e encerramento
    client      lado stdio (o processo que o navegador executa)
    ctl         ferramenta de diagnóstico `advbrctl`
    cli         pontos de entrada

Nada aqui coleta, registra ou transporta PIN, senha, conteúdo de certificado
ou dados pessoais do titular.
"""

__version__ = "2.1.0"

#: Nome usado em logs e em mensagens de erro.
PROGRAM_NAME = "advbr-websigner"

#: Chaves de ambiente reconhecidas (documentadas em docs/configuration.md).
ENV_PREFIX = "ADVBR_"

__all__ = ["__version__", "PROGRAM_NAME", "ENV_PREFIX"]
