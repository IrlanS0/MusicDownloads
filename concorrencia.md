# Concorrência na prática

[MusicDownloads](../README.md) · [Documentação](README.md)

O programa cria uma tarefa assíncrona por faixa. Enquanto uma aguarda a resposta do YouTube, outra pode baixar e o FFmpeg pode converter uma terceira. O Python coordena as tarefas com `asyncio`. O yt-dlp e o FFmpeg executam em processos separados.

```mermaid
flowchart LR
    A["Faixa pendente"] --> B["Download · -dl"]
    B --> C["Conversão · -c"]
    C --> D["Arquivo final e resultado"]
```

Cada etapa tem seu próprio semáforo. Com `-dl 5 -c 2`, até cinco faixas podem ocupar a etapa de download enquanto até duas ocupam a de conversão. Cada faixa aguarda a vaga da próxima etapa antes de avançar. O limite é por tarefa, escolhido pelo usuário. Cada conversão usa opções de uma thread para decodificação, codificação e filtros no FFmpeg. No `find`, as buscas têm sua própria etapa antes dos downloads e usam o valor de `-dl`.

| Situação | Ponto de partida | O que observar |
| --- | --- | --- |
| Medir com uma tarefa por etapa | `-dl 1 -c 1` | Tempo total e sucesso de cada faixa. |
| Baixar com os limites padrão | Omitir `-dl` e `-c` | Sobreposição entre downloads e conversões. |
| Computador pouco responsivo | `-dl 3 -c 1` | Uso de CPU, fila de conversão e resposta de outros aplicativos. |
| Buscas ou downloads com falhas | `-dl 2` | Tempo de espera, falhas e novas tentativas nos logs. |

Em cada execução, o padrão é **5 downloads ou buscas e 2 conversões em paralelo**. Para mudar os limites, informe `-dl N` e `-c N` no comando, inclusive ao retomar faixas pendentes. O programa aplica os limites sem perguntar e ignora valores antigos de concorrência na fila de retomada.

Em `musics find mix "Forró" --limit 20 -dl 3 -c 1`, o programa consulta as primeiras 20 posições da playlist escolhida. Se você optar pelo download, ele baixa até três faixas ao mesmo tempo e converte uma por vez.

Durante o processamento, a barra mostra `D` e `C`, com as tarefas ativas em cada etapa em relação ao limite escolhido. A porcentagem acompanha faixas encerradas, incluindo sucessos e falhas.

No terminal interativo, os títulos das faixas aparecem em magenta e os links em ciano. As mensagens identificam sucessos em verde, avisos em amarelo e falhas em vermelho. Após o processamento, o resumo mostra os totais e indica onde consultar os logs e a fila de pendências. Saídas redirecionadas e `TERM=dumb` usam mensagens simples. `NO_COLOR=1` desativa as cores, e terminais sem Unicode recebem caracteres ASCII.

## Roteiro de estudo

| Conceito | Onde observar no projeto | Leitura |
| --- | --- | --- |
| Corrotinas e tarefas | `execute` usa `create_task` para iniciar cada faixa e `as_completed` para registrar os resultados conforme terminam. | [Corrotinas e tarefas](https://docs.python.org/3.11/library/asyncio-task.html) |
| Limites de concorrência | `run_song` espera uma vaga no semáforo de download ou de conversão. `search_songs` limita as buscas da mesma forma. | [Semáforos no asyncio](https://docs.python.org/3.11/library/asyncio-sync.html#semaphore) |
| Processos externos e cancelamento | `process` aguarda cada subprocesso. Ao cancelar a tarefa ou atingir o prazo, encerra o processo e libera a vaga. | [Subprocessos assíncronos](https://docs.python.org/3.11/library/asyncio-subprocess.html) |
| Ordem estável com tarefas concorrentes | `assign_indexes` reserva os índices antes da execução. Faixas resolvidas em momentos diferentes preservam a numeração atribuída. | [Reserva de índices](../src/remessa_musicas/processing/state.py) |

Com `-dl 1 -c 1`, o download de uma faixa e a conversão de outra ainda podem ocorrer ao mesmo tempo. Use o teste abaixo para observar essa sobreposição com processos simulados, sem rede. Execute na raiz do repositório em um ambiente Python com as dependências do projeto instaladas.

```bash
PYTHONPATH=src:tests python3 -m unittest \
  test_cli.ExecutionTests.test_independent_concurrency_limits -v
```

Para medir uma remessa real, use a mesma lista, o mesmo formato e pastas de destino novas. Compare o tempo total e o número de falhas, observando os contadores e os logs para descobrir em qual etapa as faixas esperam.

```bash
time musics add -f lista.csv -dl 1 -c 1 -de "$(mktemp -d)" -y
time musics add -f lista.csv -dl 5 -c 2 -de "$(mktemp -d)" -y
```

Como exercício, mantenha `-c 1` e varie só `-dl`. Depois, faça o inverso. Se aumentar `-dl` encher a fila de conversão sem reduzir o tempo total, a conversão é uma candidata a gargalo. Se as falhas começarem a subir com `-dl`, confira os logs e compare com uma execução com menos downloads ativos.
