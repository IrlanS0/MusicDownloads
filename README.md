# Remessa de músicas

Aplicativo de terminal para organizar remessas de áudio de conteúdo que você pode baixar. Uma URL acessível não garante autorização de uso ou sucesso do download. Respeite os direitos do titular e os termos da plataforma.

## Instalação (Ubuntu/Linux)

Requer Python 3.11+, `ffmpeg`/`ffprobe`, `pipx` e, para suporte completo ao YouTube, um runtime JavaScript compatível com `yt-dlp-ejs` (Deno é recomendado pelo projeto yt-dlp). Consulte a [documentação de EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS) para instalar/configurar o runtime.

```bash
sudo apt update
sudo apt install ffmpeg pipx
pipx ensurepath
```

Feche e abra o terminal após `pipx ensurepath`. Na raiz do projeto (onde fica `pyproject.toml`), instale:

```bash
pipx install --include-deps .
yt-dlp --version
musics -dg
```

### Instalação do yt-dlp

O comando `pipx install --include-deps .` instala o projeto e sua dependência `yt-dlp[default]`. A opção `--include-deps` disponibiliza também o executável `yt-dlp` no terminal, necessário porque o programa o chama como processo externo. Não é preciso instalar outra cópia quando essa opção é utilizada.

Se você já instalou o projeto com `pipx install .` e o diagnóstico informa que `yt-dlp` está ausente, execute novamente na raiz do projeto:

```bash
pipx install --force --include-deps .
yt-dlp --version
musics -dg
```

Para atualizar apenas o yt-dlp dentro do ambiente do projeto:

```bash
pipx runpip remessa-musicas install --upgrade "yt-dlp[default]"
yt-dlp --version
```

Para atualizar o projeto a partir dos arquivos locais, execute `pipx install --force --include-deps .` novamente após obter a versão desejada do código.

Como alternativa, se preferir manter o executável do yt-dlp instalado separadamente, use os comandos abaixo **em vez** da instalação com `--include-deps`:

```bash
pipx install .
pipx install "yt-dlp[default]"
yt-dlp --version
```

Nessa alternativa, atualize o executável com `pipx upgrade yt-dlp`. Evite misturar os dois métodos para não criar conflitos entre executáveis com o mesmo nome.

O extra `[default]` inclui as dependências Python recomendadas pelo yt-dlp, incluindo os componentes EJS; `ffmpeg`/`ffprobe` e o runtime JavaScript precisam ser instalados separadamente. Se o runtime for Node em vez de Deno, configure-o conforme a [documentação oficial de EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS).

Referências: [instalação oficial do yt-dlp](https://github.com/yt-dlp/yt-dlp/wiki/Installation) e [exposição de comandos das dependências pelo pipx](https://pipx.pypa.io/stable/how-to/expose-apps.html).

## Uso

Edite uma cópia de `exemplos/remessa.yaml` e use:

```yaml
formato: "mp3"
qualidade: 192
albuns:
  - nome: "Álbum 1"
    musicas:
      - nome: "Primeira faixa"
        url: "https://www.youtube.com/watch?v=ID_1"
      - nome: "Segunda faixa"
        url: "https://www.youtube.com/watch?v=ID_2"
  - nome: "Álbum 2"
    musicas:
      - nome: "Primeira faixa"
        url: "https://www.youtube.com/watch?v=ID_3"
```

Cada álbum vira uma pasta na biblioteca de músicas. Nomes de faixas podem se repetir em álbuns diferentes; no mesmo álbum, apenas a primeira ocorrência é considerada. O formato anterior (`pasta` e `musicas` na raiz) deve ser convertido para `albuns`.

Links repetidos no mesmo álbum também geram um aviso: somente a primeira faixa é considerada, mesmo que os nomes sejam diferentes. URLs `youtu.be`, `watch?v=`, `shorts`, `embed` e `live` que apontem para o mesmo vídeo são reconhecidas; parâmetros de playlist, rádio e tempo não criam uma faixa diferente. A verificação ocorre na leitura da lista e antes do download, inclusive após editar links na retomada. O mesmo vídeo pode aparecer em álbuns diferentes. Essa verificação considera a lista da execução, sem consultar um histórico global de downloads.

```bash
musics -v minha-remessa.yaml
music add -f minha-remessa.yaml
musics -r minha-remessa.yaml
```

### Buscar músicas pelo nome

```bash
musics find
musics find -f minhas-musicas.txt
musics find -f minhas-musicas.csv
```

No TXT, escreva um nome por linha. No CSV, use uma coluna com os nomes, com ou sem cabeçalho `nome`. Para definir o álbum por faixa, use as colunas `nome,album`. Linhas sem álbum usam o nome do arquivo sem a extensão, assim como as listas TXT. Para distinguir faixas com o mesmo nome, informe `Artista - Música`. A busca avalia até 15 resultados do YouTube por entrada e escolhe o vídeo correspondente com mais visualizações entre os que têm essa contagem. Quando a contagem não aparece em nenhum deles, usa a primeira correspondência.

O modo por arquivo gera `<nome>_find.csv` na mesma pasta do original. O CSV registra a consulta, o link, o título encontrado, as visualizações e o status. Faixas sem resultado ficam com a URL em branco. Você pode revisar esse arquivo e reaproveitá-lo com `musics add -f <nome>_find.csv`. Reexecutar a busca para a mesma lista atualiza o CSV gerado.

O `find` também aceita `Música - Artista` e nomes copiados de arquivos como `12 - Música - Artista.mp3`. Na busca, o número e a extensão são ignorados. A lista de resultados mantém a ordem de entrada.

Quando há resultados, `find` pergunta se você quer baixá-los. Enter confirma e `n` encerra após a busca. Com `-f`, o álbum vem da lista e já aparece no CSV gerado. A busca avulsa pede o álbum após a confirmação. Apenas os resultados encontrados são baixados.

Para escolher a versão manualmente, use `musics find --review` ou `musics find -f lista.csv --review`. O terminal lista as opções com título, link e, quando disponíveis, canal, duração e visualizações. Abra os links no navegador para ouvir as versões. Digite o número da que você quer, pressione Enter para selecionar a primeira ou digite `0` para pular a faixa. No modo por arquivo, o CSV salva o link escolhido e marca as faixas puladas. A confirmação de download vem depois da revisão.

### Retomada de falhas e interrupções

O programa mantém automaticamente `downloads/retomada.json` no diretório de onde você executa os comandos. Essa fila reúne faixas pendentes de diferentes remessas (YAML, CSV, TXT ou cadastro interativo), incluindo falhas de download, conversão e publicação do áudio. Cada item preserva álbum, nome, URL, formato, qualidade, configurações e destino. A fila é atualizada a cada resultado: faixas concluídas são removidas; falhas e faixas interrompidas permanecem. Execute no mesmo diretório para encontrar a fila padrão.

```bash
musics -r                         # retoma somente a primeira faixa pendente
musics -r -f                    # retoma todas as faixas da fila padrão
musics -r -f outra/retomada.json # retoma uma fila indicada
musics -r -f lista.csv          # retoma uma lista CSV (também aceita TXT e YAML)
musics -r remessa.yaml            # forma anterior continua disponível
```

Use `-y` para dispensar a confirmação ou `-de PASTA` para escolher outro destino. Se não houver pendências, o programa informa isso e encerra sem baixar. O arquivo JSON é gerenciado pelo programa; conserve-o separado dos logs de sessão. Os arquivos de retomada são criados a partir das execuções desta versão; falhas anteriores podem ser processadas novamente com a lista original para entrar na fila.

O programa pula páginas de busca e outros links que não apontam diretamente para um vídeo do YouTube. A consulta de metadados tem um limite de 45 segundos e o download tem um limite de 5 minutos por tentativa. Ao atingir esse prazo, a faixa vai para a fila de retomada e o programa continua com as demais.

Depois de processar todas as faixas, `musics add` e as operações de retomada mostram os links pendentes, com o nome da música quando disponível. Responda `s` para fornecer novos links e tentar essas faixas novamente. Responda `n` para deixar todas na fila ou pressione Enter ao fornecer um link para adiar só aquela faixa. Com `-y`, o programa guarda as pendências sem perguntar. Links corrigidos são registrados na fila e os arquivos CSV, TXT e YAML de origem ficam intactos.

Se a consulta ao YouTube falhar e a faixa não tiver um nome de reserva, ela fica na fila com o índice reservado. `musics -r` ou `musics -r -f` consulta o link novamente. Se o título ainda faltar, a retomada interativa pede o nome da música. Enter adia a faixa. Com `-y`, ela continua na fila para uma próxima tentativa.

### Adição interativa e importação de listas

Execute `musics add` e informe o nome da pasta (álbum) e o link do YouTube. O yt-dlp consulta o título, o artista e, quando disponível para MP3, a miniatura. O arquivo sai como `1 - Nome da música - Artista.mp3`. Em cada pasta, o programa usa o primeiro número disponível. Uma lista de 59 faixas em uma pasta vazia reserva os números de 1 a 59 na ordem da lista. Uma faixa pendente mantém sua posição quando o link é corrigido, mesmo se for baixada depois das outras. O formato padrão é MP3 a 192 kb/s.

A padronização remove marcadores como “Official Video”, “Clipe Oficial” e “Lyrics” e normaliza espaços. Preserva indicações como “Ao vivo” e “Acústico” e coloca participações junto ao artista. Se não houver artista nos dados nem no título do vídeo, o arquivo usa “Artista desconhecido”. O MP3 recebe as tags e a miniatura como capa quando ela puder ser incorporada.

Para várias faixas, crie um arquivo CSV UTF-8 com o cabeçalho `album,url`. A coluna opcional `nome` fornece um título de reserva se a consulta não encontrar um. O YAML também aceita itens com apenas `url`.

```csv
album,url
Álbum 1,https://www.youtube.com/watch?v=ID_1
Álbum 1,https://www.youtube.com/watch?v=ID_2
Álbum 2,https://www.youtube.com/watch?v=ID_3
```

No TXT UTF-8, use `álbum | URL` ou `álbum | nome | URL` quando quiser informar um título de reserva. Linhas vazias ou iniciadas por `#` são ignoradas.

```text
Álbum 1 | https://www.youtube.com/watch?v=ID_1
Álbum 2 | Outra faixa | https://www.youtube.com/watch?v=ID_3
```

```bash
music add -f lista.csv
music add -f lista.txt
music add -f               # pergunta o caminho do arquivo
music add -f lista.csv -y  # dispensa a confirmação da importação
```

Os nomes de álbum podem se repetir entre linhas; as faixas serão agrupadas na mesma pasta. Se o nome de uma música se repetir no mesmo álbum, o programa avisa e ignora as ocorrências posteriores, preservando a primeira. Também é possível usar `-de PASTA` para escolher outro destino. Uma nova execução com a mesma lista retoma faixas concluídas pelo mesmo comando; os logs e o estado ficam em `downloads/`.

Os áudios são salvos na pasta de músicas do usuário (`Músicas/<álbum>` no Windows em português; no Linux, segue `XDG_MUSIC_DIR`; no macOS, `~/Music`). Use `-de /caminho/para/musicas` ou `--destination` para escolher outra pasta base. Os logs ficam em `downloads/<nome-do-yaml>-<id>/sessoes/` no diretório de onde o comando é executado. O identificador evita misturar remessas com nomes de arquivo iguais em locais diferentes. O programa mantém somente as três sessões mais recentes de logs; as antigas são removidas automaticamente após a execução. O estado `downloads/<nome-do-yaml>-<id>/resultado.json` fica separado dos logs e é preservado para permitir `-r`. Não edite esse arquivo manualmente. A opção `-y`/`--yes` dispensa a pergunta interativa, mas somente use para arquivos cujo conteúdo você conhece.

| Operação | Flag curta | Flag longa |
| --- | --- | --- |
| Diagnosticar dependências | `-dg` | `--diagnose` |
| Validar remessa | `-v ARQUIVO` | `--validate ARQUIVO` |
| Baixar remessa | `add -f ARQUIVO` | `add --file ARQUIVO` |
| Retomar uma faixa pendente | `-r` | `--resume` |
| Retomar uma lista ou fila | `-r -f [ARQUIVO]` | `--resume --file [ARQUIVO]` |
| Retomar remessa indicada | `-r ARQUIVO` | `--resume ARQUIVO` |
| Escolher destino | `-de PASTA` | `--destination PASTA` |
| Confirmar execução | `-y` | `--yes` |
| Exibir ajuda | `-h` | `--help` |

Escolha uma operação por execução. As formas `-dg` e `-de` distinguem diagnóstico e destino. Exemplo: `music add -f minha-remessa.yaml -de ./audio -y`. Os nomes dos comandos estão em inglês; mensagens e ajuda permanecem em português. As chaves do YAML continuam em português.

### Remover músicas

```bash
music rm                         # pergunta álbum e nome da música, sem extensão
music rm -f lista.csv             # remove faixas listadas no arquivo
music rm -f                      # pergunta o caminho do arquivo
music rm -f lista.txt -de ./audio # escolhe a pasta base
music rm -f remessa.yaml -y       # mostra o plano e exclui sem perguntar
```

`musics rm` também funciona. O programa mostra os caminhos encontrados e pede confirmação antes de excluir definitivamente. Se o nome mudou durante o download, execute a remoção no mesmo diretório da execução original para aproveitar o histórico em `downloads/`. O programa também usa o título encontrado pelo `find` e reconhece nomes com número e artista no formato `12 - Música - Artista.mp3`. Se a busca por nome deixar dúvida entre faixas diferentes, o programa avisa e pede que você use o link original ou o nome completo. A remoção é restrita a arquivos de áudio na pasta do álbum e ignora links simbólicos.

É possível reutilizar as listas de `add` e os CSV gerados por `find`. No CSV, informe o `album` e pelo menos uma coluna `nome` ou `url`. No TXT, use `álbum | nome`, `álbum | URL` ou `álbum | nome | URL`. No YAML, cada faixa em `musicas` pode ter `nome`, `url` ou os dois. As flags de concorrência de `add` são aceitas por `rm` por compatibilidade, mas a exclusão é sequencial. A remoção não exige yt-dlp ou FFmpeg.

**Mudança de comandos:** `-dir`/`--directory` foram substituídas por `-f`/`--file`. `-d`/`--download` foram removidas; use `music add -f arquivo.yaml` para baixar remessas, incluindo YAML. Na retomada, use `musics -r -f [ARQUIVO]`.

### Variações e erros ao digitar flags

As flags aceitam um ou dois hífens e letras maiúsculas ou minúsculas: `--f`, `-file`, `-validate` e `--VALIDATE` funcionam como suas formas documentadas. Hífens tipográficos copiados de mensagens (`–` e `—`) também são reconhecidos. Isso vale para `music add` e para as operações de `musics`, inclusive retomada. Caminhos e valores preservam sua escrita original; para um nome de arquivo que começa com hífen, use `--file=-lista.yaml` ou um caminho como `./-lista.yaml`.

Se você escrever `musics --validte lista.yaml`, o programa informa que a flag é desconhecida e sugere `--validate`. Erros de escrita recebem sugestões para você escolher e executar novamente; abreviações parciais e flags curtas combinadas, como `-dy`, não são aceitas. Quando faltar um valor ou houver conflito entre operações, a mensagem explica o problema em português.

Durante o processamento, o terminal exibe um spinner, uma barra de progresso em magenta, músicas processadas/total, sucessos, falhas e tempo decorrido. Os contadores `D` e `C` indicam downloads e conversões ativos; em terminais largos, os rótulos aparecem por extenso e incluem a fila. A porcentagem considera faixas encerradas (sucessos ou falhas), não os bytes baixados. A barra se adapta à largura do terminal e o cursor é restaurado ao concluir ou cancelar. Não requer uma flag adicional. Saídas redirecionadas e `TERM=dumb` usam mensagens simples; `NO_COLOR=1` desativa cores, e terminais sem Unicode recebem caracteres ASCII.

No terminal interativo, antes de processar, o programa pergunta quantos downloads e conversões simultâneos você deseja. Enter mantém os valores sugeridos. Você também pode usar `-dl N`/`--downloads N` e `-c N`/`--conversions N`, inclusive no `music add` e na retomada. Com `-y` ou entrada redirecionada, usa as flags ou as configurações salvas sem perguntar. A barra exibe contagem ativa/limite escolhido para cada etapa.

Os valores sugeridos são 5 downloads e 2 conversões. Se houver valores no YAML ou na fila de retomada, o programa sugere esses valores. Você pode escolher qualquer inteiro positivo para cada etapa. Downloads e conversões usam os números escolhidos de forma independente, mesmo que a soma ultrapasse o número de processadores lógicos. O FFmpeg continua com uma thread por etapa de decodificação, codificação e filtros.

Valores altos podem sobrecarregar a CPU, a rede ou o disco. Se notar lentidão, use `-dl 3 -c 2`. Ao buscar vários títulos com `find`, o terminal pede quantas buscas fazer ao mesmo tempo e reaproveita a escolha para os downloads. A flag `-dl` define esse valor diretamente.

```bash
music add -f lista.csv -dl 3 -c 2
musics -r -f --downloads 3 --conversions 1
```

`original` preserva o contêiner de áudio obtido, como `.webm` ou `.m4a`. Nos demais formatos, a conversão pode perder qualidade e um bitrate maior não recupera detalhes ausentes da fonte.

Ao interromper com Ctrl+C, arquivos temporários são descartados; `musics -r ARQUIVO` baixa novamente itens ainda não concluídos. O resultado final de cada item só é publicado após terminar a conversão. Atualizações da plataforma, indisponibilidade de vídeos e restrições de acesso podem causar falhas individuais.
