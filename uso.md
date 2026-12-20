# Baixar, buscar e organizar músicas

[MusicDownloads](../README.md) · [Documentação](README.md)

## Primeiro download

Depois de [instalar o MusicDownloads](instalacao.md), execute o comando abaixo.

```bash
musics add
```

Informe o nome da pasta do álbum e cole o link direto de um vídeo do YouTube que você pode baixar. Ao terminar, o terminal mostra o caminho do arquivo. Por padrão, a faixa sai em MP3 a 192 kb/s, dentro da pasta de músicas do usuário.

## Vários links no mesmo álbum

```bash
musics add -re
```

O programa pede o álbum uma vez. Cole um link por linha e pressione **Enter em uma linha vazia** para iniciar a remessa. A numeração das faixas segue a ordem dos links. Se encerrar antes do primeiro link, o programa sai. A forma longa da opção é `--repeat`.

## Arquivos de áudio

O yt-dlp consulta o título, o artista e, quando disponível para MP3, a miniatura. O arquivo sai como `1 - Nome da música - Artista.mp3`. Em cada pasta, o programa usa o primeiro número disponível. Uma lista de 59 faixas em uma pasta vazia reserva os números de 1 a 59 na ordem da lista. Uma faixa pendente mantém sua posição quando o link é corrigido, mesmo se for baixada depois das outras.

A padronização remove marcadores como “Official Video”, “Clipe Oficial” e “Lyrics” e normaliza espaços. Preserva indicações como “Ao vivo” e “Acústico” e coloca participações junto ao artista. Se não houver artista nos dados nem no título do vídeo, o arquivo usa “Artista desconhecido”. O MP3 recebe as tags e a miniatura como capa quando ela puder ser incorporada.

Ao retomar uma fila antiga que especifique o formato `original`, o programa preserva o contêiner de áudio obtido, como `.webm` ou `.m4a`. Nos demais formatos, a conversão pode perder qualidade. Um bitrate maior não recupera detalhes ausentes da fonte.

Os áudios são salvos na pasta de músicas do usuário (`Músicas/<álbum>` no Windows em português; no Linux, usa a pasta indicada por `XDG_MUSIC_DIR` em `~/.config/user-dirs.dirs`, com `~/Music` como padrão; no macOS, `~/Music`). Use `-de /caminho/para/musicas` ou `--destination` para escolher outra pasta base. A opção `-y`/`--yes` dispensa a pergunta interativa, mas somente use para arquivos cujo conteúdo você conhece.

## Importar uma lista CSV ou TXT

Para importar faixas com `musics add -f`, crie um arquivo CSV UTF-8 com o cabeçalho `album,url`. A coluna opcional `nome` fornece um título de reserva se a consulta não encontrar um.

```csv
album,url
Álbum 1,https://www.youtube.com/watch?v=ID_1
Álbum 1,https://www.youtube.com/watch?v=ID_2
Álbum 2,https://www.youtube.com/watch?v=ID_3
```

Consulte o [exemplo de lista CSV](../exemplos/remessa.csv) e substitua os links de exemplo pelos seus.

No TXT UTF-8, use `álbum | URL` ou `álbum | nome | URL` quando quiser informar um título de reserva. Linhas vazias ou iniciadas por `#` são ignoradas.

```text
Álbum 1 | https://www.youtube.com/watch?v=ID_1
Álbum 2 | Outra faixa | https://www.youtube.com/watch?v=ID_3
```

```bash
musics add -f lista.csv
musics add -f lista.txt
musics add -f               # pergunta o caminho do arquivo
musics add -f lista.csv -y  # dispensa a confirmação da importação
```

Os nomes de álbum podem se repetir entre linhas; as faixas serão agrupadas na mesma pasta. Se o nome de uma música se repetir no mesmo álbum, o programa avisa e ignora as ocorrências posteriores, preservando a primeira. Também é possível usar `-de PASTA` para escolher outro destino. Uma nova execução com a mesma lista reaproveita o histórico das faixas concluídas.

## Buscar músicas pelo nome

```bash
musics find
musics find -f minhas-musicas.txt
musics find -f minhas-musicas.csv
```

No TXT, escreva um nome por linha. No CSV, use uma coluna com os nomes, com ou sem cabeçalho `nome`. Para definir o álbum por faixa, use as colunas `nome,album`. Linhas sem álbum usam o nome do arquivo sem a extensão, assim como as listas TXT. Para distinguir faixas com o mesmo nome, informe `Artista - Música`. A busca avalia até 15 resultados do YouTube por entrada e escolhe o vídeo correspondente com mais visualizações entre os que têm essa contagem. Quando a contagem não aparece em nenhum deles, usa a primeira correspondência.

O modo por arquivo gera `<nome>_find.csv` na mesma pasta do original. O CSV registra a consulta, o link, o título encontrado, as visualizações e o status. Faixas sem resultado ficam com a URL em branco. Você pode revisar esse arquivo e reaproveitá-lo com `musics add -f <nome>_find.csv`. Reexecutar a busca para a mesma lista atualiza o CSV gerado.

O `find` também aceita `Música - Artista` e nomes copiados de arquivos como `12 - Música - Artista.mp3`. Na busca, o número e a extensão são ignorados. A lista de resultados mantém a ordem de entrada.

Quando há resultados, `find` pergunta se você quer baixá-los. Enter confirma e `n` encerra após a busca. Com `-f`, o álbum vem da lista e já aparece no CSV gerado. A busca avulsa pede o álbum após a confirmação. Apenas os resultados encontrados são baixados.

Para escolher a versão manualmente, use `musics find --review` ou `musics find -f lista.csv --review`. O terminal lista até 15 vídeos por faixa. As correspondências por título e artista aparecem primeiro, seguidas pelos demais resultados da busca. Cada opção mostra título, link e, quando disponíveis, canal, duração e visualizações. Abra os links no navegador para ouvir as versões. Digite o número da que você quer, pressione Enter para selecionar a primeira ou digite `0` para pular a faixa. No modo por arquivo, o CSV salva o link escolhido e marca as faixas puladas. A confirmação de download vem depois da revisão.

## Buscar faixas de um álbum

```bash
musics find album
```

Digite o nome do álbum, como `2 é Demais`. Use `Artista - Álbum` para refinar a busca. O comando procura playlists públicas no YouTube e lista no terminal as faixas disponíveis na ordem da playlist, com o link de cada vídeo para abrir no navegador.

Depois da lista, escolha `1` para baixar as faixas disponíveis, `2` para salvar os links em um CSV na pasta atual ou `0` para sair. Enter também encerra o menu. O CSV mantém a ordem das faixas e pode ser usado depois com `musics add -f`.

## Buscar e baixar mixes e playlists

```bash
musics find mix
musics find mix "Forró pé de serra" --limit 10
```

Sem argumentos, o comando pede um nome ou link. Na busca por nome, escolha entre até 15 playlists públicas do YouTube. Digite o número da lista, pressione Enter para abrir a primeira ou digite `0` para sair.

Para abrir um Mix específico, copie o link completo do YouTube ou YouTube Music com o parâmetro `list=`. Cole no terminal quando o programa pedir ou passe o link entre aspas no comando. Substitua os identificadores abaixo pelos do seu link.

```bash
musics find mix "https://www.youtube.com/watch?v=ID_DO_VIDEO&list=RDID_DO_VIDEO" --limit 15
musics find mix "https://www.youtube.com/playlist?list=ID_DA_PLAYLIST" -de ./audio
```

Mixes automáticos (`list=RD…`) podem mudar a cada consulta. Por padrão, o programa lê as primeiras 25 posições desses mixes e a lista inteira nas demais playlists. Use `--limit N` com um inteiro positivo para escolher quantas posições consultar. Vídeos repetidos, privados, removidos ou identificados como transmissões ao vivo ou agendadas podem reduzir o número de faixas exibidas.

Confira os títulos e links antes de escolher uma opção.

- **1** baixa um MP3 por faixa na pasta com o nome da lista, na ordem exibida. Para retomar pendências, use `musics -r -f`.
- **2** salva a seleção em `<nome>_mix.csv` na pasta atual. Use `musics add -f "arquivo_mix.csv"` com o nome gerado para baixar essa mesma seleção depois, mesmo que o Mix mude.
- **0** ou **Enter** encerra sem baixar nem exportar.

## Remover músicas

```bash
musics rm                         # pergunta álbum e nome da música, sem extensão
musics rm -f lista.csv             # remove faixas listadas no arquivo
musics rm -f                      # pergunta o caminho do arquivo
musics rm -f lista.txt -de ./audio # escolhe a pasta base
musics rm -f lista.csv -y          # mostra o plano e exclui sem perguntar
```

O programa mostra os caminhos encontrados e pede confirmação antes de excluir definitivamente. Se o nome mudou durante o download, o programa consulta o histórico na pasta de estado para localizar a faixa. O programa também usa o título encontrado pelo `find` e reconhece nomes com número e artista no formato `12 - Música - Artista.mp3`. Se a busca por nome deixar dúvida entre faixas diferentes, o programa avisa e pede que você use o link original ou o nome completo. A remoção é restrita a arquivos de áudio na pasta do álbum e ignora links simbólicos.

É possível reutilizar as listas de `add` e os CSV gerados por `find`. No CSV, informe o `album` e pelo menos uma coluna `nome` ou `url`. No TXT, use `álbum | nome`, `álbum | URL` ou `álbum | nome | URL`. As flags de concorrência de `add` são aceitas por `rm` por compatibilidade, mas a exclusão é sequencial. A remoção não exige yt-dlp ou FFmpeg.

**Mudança de comandos:** `-dir`/`--directory` foram substituídas por `-f`/`--file`. `-d`/`--download` foram removidas; use `music add -f lista.csv` para baixar remessas. Na retomada, use `musics -r -f [ARQUIVO]`.

Para continuar um download interrompido, consulte o guia de [retomada e logs](retomada.md).
