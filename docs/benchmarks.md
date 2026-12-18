# Benchmarks

Medições reais nesta estação com `scripts/bench.py` (dados brutos em
`docs/benchmarks.json`). Reproduza com:

```bash
env -u LD_LIBRARY_PATH python3 -B scripts/bench.py
```

`env -u LD_LIBRARY_PATH` importa: um ambiente de editor que embarca o próprio
Python pode exportar `LD_LIBRARY_PATH` e contaminar processos filhos.

## Ambiente

| Item | Valor |
|---|---|
| SO | CachyOS, kernel `7.3.7-2-cachyos` |
| CPU/plataforma | `znver4` / x86_64-v4 |
| glibc | 2.44 |
| Xwayland | 24.1.15 |
| Python | 3.14.10 |
| calendário | amostras colhidas em 14/12/2026, sessão Wayland (Umbriel 1.0.0) |

## Resultados

| # | Medição | n | mediana | p95 | o que significa |
|---|---|---|---|---|---|
| B | spawn de processo nativo (`python3 -c pass`) | 20 | 5,7 ms | 6,0 ms | referência do SO |
| C | `websigner` **nativo** respondendo `getVersion` | 5 | **213,9 ms** | 237,8 ms | caminho nativo real, do `exec` à resposta |
| D1 | partida fria do wrapper (lançador → daemon → 1ª resposta) | 5 | 84,0 ms | 86,7 ms | o que o primeiro comando do navegador paga, com assinador sintético |
| D2 | `getVersion` aquecido (novo lançador, daemon já vivo) | 20 | **23,3 ms** | 23,9 ms | custo por conexão depois do primeiro comando |
| E | daemon ocioso (5 s) | 1 | 0,2 % CPU | — | 18 708 kB RSS, 3 threads, 9 descritores |
| F | encerramento por `advbr_ctl shutdown` | 1 | **0,01 s** | — | socket removido, sem órfão |

Medições complementares da finalização (runtime temporário, assinador
sintético): partida fria 92,9 ms (n=3), `getVersion` aquecido 23,0 ms (n=10),
ocioso 0,0 % CPU / 24,1 MiB RSS / 3 threads / 12 fds, encerramento 0,01 s;
`websigner` nativo (Softplan 2.15.0, sem PIN) respondeu `getVersion` em
313,3 ms / 236,4 ms / 231,1 ms.

### Leitura honesta dos números

- **C = 213,9 ms** é o caminho nativo **real** (componente proprietário, .NET 8,
  extração do bundle). Serve como prova de que o caminho nativo funciona e como
  linha de base.
- **D1 = 84 ms** é o custo de subir o daemon do zero. Só é pago uma vez por
  sessão (ou depois de idle/erro).
- **D2 = 23,3 ms** é o custo por conexão depois do primeiro comando.
- **E = 0,2 % de CPU ocioso** com 3 threads: uma do `accept`, uma do watchdog,
  uma do cliente conectado. O watchdog **não** varre `/proc` quando há cliente
  conectado (só aritmética de tempo).

**O que não foi medido:** tempo de assinatura real, tempo de login no e-SAJ e
comportamento com o token. Exigem o usuário, o PIN e um documento — fora do que
se automatiza aqui.

## Metodologia e limites

- `time.perf_counter` em volta da chamada completa, sem aquecimento exceto onde
  indicado.
- p95 calculado por posto (ordenação), não por interpolação.
- Amostras pequenas (5) em tudo que cria processo externo: o objetivo é ordem de
  grandeza e comparação, não precisão de microssegundo.
- Medido em sessão gráfica **ativa**, com navegador e editor abertos. Máquina
  ociosa tende a números menores; a comparação relativa se mantém.
- Não foi aplicado nenhum ajuste de scheduler, CPU, governador ou memória — de
  propósito: medir o sistema como ele é.

## Como repetir e o que esperar de diferente

`C` depende de o componente existir em `/usr/lib/advbr/components/websigner/bin/websigner`
(ou do diretório indicado por `ADVBR_COMPONENTS_DIR`). Sem ele, o script
registra `estado: ausente` em vez de inventar número.
