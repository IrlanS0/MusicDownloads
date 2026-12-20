# Retomar downloads e consultar os logs

[MusicDownloads](../README.md) · [Documentação](README.md)

## Retomar faixas pendentes

A fila padrão fica em `retomada.json` na pasta de estado do aplicativo e pode ser retomada de qualquer diretório. Ela reúne faixas pendentes de diferentes remessas (CSV, TXT ou cadastro interativo), incluindo falhas de download, conversão e publicação do áudio. Cada item preserva álbum, nome, URL, formato, qualidade, configurações e destino. A cada resultado, faixas concluídas saem da fila e faixas com falhas ou interrupções permanecem pendentes.

```bash
musics -r                         # retoma somente a primeira faixa pendente
musics -r -f                    # retoma todas as faixas da fila padrão
musics -r -f outra/retomada.json # retoma uma fila indicada
musics -r -f lista.csv          # retoma uma lista CSV (também aceita TXT)
```

Se um download de `musics find mix` falhar, use `musics -r -f` para retomar a fila inteira, incluindo as faixas pendentes do mix. A fila guarda os links individuais da seleção original, mesmo que o YouTube mude as recomendações.

Use `-y` para dispensar a confirmação ou `-de PASTA` para escolher outro destino. Se não houver pendências, o programa informa isso e encerra sem baixar. O programa gerencia esse arquivo JSON e guarda os logs de sessão em pastas separadas.

O programa pula páginas de busca e outros links que não apontam diretamente para um vídeo do YouTube. A consulta de metadados tem um limite de 45 segundos e o download tem um limite de 5 minutos por tentativa. Ao atingir esse prazo, a faixa vai para a fila de retomada e o programa continua com as demais.

Depois de processar todas as faixas, `musics add` e as operações de retomada mostram os links pendentes, com o nome da música quando disponível. Responda `s` para fornecer novos links e tentar essas faixas novamente. Responda `n` para deixar todas na fila ou pressione Enter ao fornecer um link para adiar só aquela faixa. Com `-y`, o programa guarda as pendências sem perguntar. Links corrigidos são registrados na fila e os arquivos CSV e TXT de origem ficam intactos.

Se a consulta ao YouTube falhar e a faixa não tiver um nome de reserva, ela fica na fila com o índice reservado. `musics -r` ou `musics -r -f` consulta o link novamente. Se o título ainda faltar, a retomada interativa pede o nome da música. Enter adia a faixa. Com `-y`, ela continua na fila para uma próxima tentativa.

Ao interromper com Ctrl+C, arquivos temporários são descartados. Para continuar a partir de uma lista, use `musics -r -f lista.csv` ou `musics -r -f lista.txt`. Para uma fila JSON específica, use `musics -r -f caminho/retomada.json`. A publicação do arquivo final ocorre depois da conversão. Atualizações da plataforma, indisponibilidade de vídeos e restrições de acesso podem causar falhas individuais.

## Onde ficam os logs e a fila

No Ubuntu, o MusicDownloads guarda os logs, o histórico de downloads e a fila de retomada em `~/.local/state/musicdownloads/`. Se `XDG_STATE_HOME` for um caminho absoluto, usa `$XDG_STATE_HOME/musicdownloads/`.

Cada lista tem uma pasta `<nome-da-lista>-<id>/` dentro da pasta de estado. O identificador distingue listas de mesmo nome em caminhos diferentes. O programa guarda as três sessões de log mais recentes em `sessoes/` e registra os resultados em `resultado.json`. A fila `retomada.json` reúne as pendências de todas as remessas.

O resumo da remessa indica o caminho do relatório e da sessão. O diagnóstico de cada faixa fica no arquivo `execucao.log` dentro da pasta da sessão. Buscas registram seus diagnósticos em `busca.log`. Os logs de diagnóstico são arquivos de texto UTF-8, com um bloco por execução do yt-dlp ou do FFmpeg. Cada bloco registra o horário em UTC, a operação, o resultado e a duração.

Para trazer dados de uma versão anterior, execute `musics -r -f` no diretório que contém a antiga pasta `downloads/`. O aplicativo importa seu histórico e os logs reconhecidos, reúne as pendências com as da fila atual e depois oferece retomá-las. Repita esse passo em cada diretório que tiver dados antigos.

## Limpar o histórico, os logs e a fila

```bash
musics rm --cache     # pede confirmação e limpa os arquivos
musics rm --cache -y  # limpa os arquivos sem perguntar
musics rm --cache -F  # exclui a pasta de estado inteira sem perguntar
```

A limpeza apaga logs, histórico e a fila de faixas pendentes da pasta de estado. Os áudios ficam na biblioteca de músicas ou na pasta escolhida com `-de`.
