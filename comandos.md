# Comandos e flags

[MusicDownloads](../README.md) · [Documentação](README.md)

Use `musics` ou `music` no terminal. Os dois nomes abrem o mesmo programa. Para aprender a partir de um exemplo, siga o guia de [primeiro download](uso.md#primeiro-download).

## Comandos

| Quero… | Comando | O que acontece |
| --- | --- | --- |
| Baixar por link | `musics add` | Pede o álbum e o link da faixa. |
| Baixar vários links no mesmo álbum | `musics add -re` | Pede o álbum uma vez e recebe um link por linha. |
| Baixar uma lista | `musics add -f lista.csv` | Importa CSV ou TXT. |
| Buscar pelo título | `musics find` | Pede o nome da faixa e oferece o download. |
| Buscar faixas de um álbum | `musics find album` | Lista as faixas e oferece baixá-las ou salvar os links em CSV. |
| Consultar um mix ou playlist | `musics find mix [NOME_OU_LINK]` | Busca pelo nome ou abre um link com `list=`. Permite baixar um MP3 por faixa ou exportar a seleção em CSV. |
| Buscar uma lista e escolher versões | `musics find -f lista.txt --review` | Permite comparar as versões no navegador e salva as escolhas em `lista_find.csv`. |
| Retomar a primeira pendência | `musics -r` | Usa a primeira faixa da fila. |
| Retomar a fila inteira | `musics -r -f` | Retoma todas as pendências da fila padrão. |
| Retomar um arquivo específico | `musics -r -f lista.csv` | Aceita CSV, TXT ou um arquivo de retomada JSON. |
| Remover faixas | `musics rm` ou `musics rm -f lista.csv` | Mostra os áudios encontrados e pede confirmação. |
| Limpar os dados do aplicativo | `musics rm --cache` | Pede confirmação para apagar logs, histórico e fila, preservando a estrutura de pastas. |
| Excluir a pasta de estado | `musics rm --cache -F` | Apaga a pasta de estado inteira sem pedir confirmação. |
| Validar uma remessa | `musics -v lista.csv` | Confere a estrutura e as entradas de uma lista CSV ou TXT. |
| Verificar a instalação | `musics -dg` | Verifica yt-dlp, FFmpeg e FFprobe. |
| Atualizar a instalação | `musics update` | Atualiza o clone atual ou o registrado na instalação e reinstala via pipx. |

## Flags

| Flag curta | Flag longa | Uso |
| --- | --- | --- |
| `-f [ARQUIVO]` | `--file [ARQUIVO]` | Lê uma lista em `add`, `find` ou `rm`. Sem caminho, pergunta pelo arquivo. Em `-r -f`, usa a fila padrão. |
| `-re` | `--repeat` | Em `add`, recebe vários links para o mesmo álbum. Incompatível com `-f`. |
| `-de PASTA` | `--destination PASTA` | Define a pasta base para baixar, retomar ou remover. |
| `-dl N` | `--downloads N` | Limita downloads simultâneos e buscas em `find`. Padrão 5. |
| `-c N` | `--conversions N` | Limita conversões simultâneas. Padrão 2. |
| | `--limit N` | Em `find mix`, consulta as primeiras N posições. Por padrão, consulta 25 em mixes automáticos e todas nas demais playlists. |
| | `--review` | Em `find`, permite escolher a versão de cada faixa. |
| | `--details` | Em `update`, exibe a saída do Git e do pipx em tempo real. |
| | `--cache` | Em `rm`, limpa os arquivos da pasta de estado. Use essa opção sozinha ou com `-y` ou `-F`. |
| `-F` | `--force` | Com `rm --cache`, exclui a pasta de estado inteira sem pedir confirmação. |
| `-y` | `--yes` | Confirma a operação automaticamente. Use com cuidado em `rm`. Não combina com `--review`. |
| `-dg` · `-v` · `-r` | `--diagnose` · `--validate` · `--resume` | Formas longas das operações principais. |
| `-h` | `--help` | Mostra a ajuda geral ou a do subcomando. |

## Exemplos

```bash
# Baixar uma lista com concorrência reduzida
musics add -f lista.csv -dl 3 -c 1

# Buscar e revisar uma lista antes de baixar
musics find -f lista.txt --review -dl 3

# Escolher uma playlist e consultar as primeiras 10 posições
musics find mix "Forró pé de serra" --limit 10

# Retomar pendências usando outro destino
musics -r -f -de ./audio

# Consultar a ajuda
musics -h
musics find -h
```

## Variações e erros ao digitar flags

As flags aceitam variantes com um ou dois hífens e letras maiúsculas ou minúsculas. Por exemplo, `--f`, `-file`, `-validate` e `--VALIDATE` funcionam como suas formas documentadas. Em `rm`, a flag curta `-F` indica a exclusão da pasta de estado e `-f` indica o arquivo de entrada. Hífens tipográficos copiados de mensagens (`–` e `—`) também são reconhecidos. Isso vale para `music add` e para as operações de `musics`, inclusive retomada. Caminhos e valores preservam sua escrita original; para um nome de arquivo que começa com hífen, use `--file=-lista.csv` ou um caminho como `./-lista.csv`.

Se você escrever `musics --validte lista.csv`, o programa informa que a flag é desconhecida e sugere `--validate`. Erros de escrita recebem sugestões para você escolher e executar novamente; abreviações parciais e flags curtas combinadas, como `-dy`, não são aceitas. Quando faltar um valor ou houver conflito entre operações, a mensagem explica o problema em português.
