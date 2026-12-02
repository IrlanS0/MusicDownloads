# Remessa de músicas

Aplicativo de terminal para organizar remessas de áudio de conteúdo que você pode baixar. Uma URL acessível não garante autorização de uso ou sucesso do download. Respeite os direitos do titular e os termos da plataforma.

[Comandos e flags](#comandos-e-flags) · [Instalação](#instalação-ubuntulinux) · [Formatos de entrada](#uso) · [Concorrência na prática](#concorrência-na-prática) · [Roteiro de estudo](#roteiro-de-estudo) · [Como contribuir](#como-contribuir)

## Comandos e flags

| Quero… | Comando | O que acontece |
| --- | --- | --- |
| Atualizar a instalação | `musics update` | Atualiza o clone em `~/Programas/MusicDownloads` e reinstala via pipx. |
| Verificar a instalação | `musics -dg` | Verifica yt-dlp, FFmpeg e FFprobe. |
| Validar uma remessa | `musics -v remessa.yaml` | Confere a estrutura e as entradas do YAML. |
| Baixar por link | `musics add` | Pede o álbum e o link da faixa. |
| Baixar uma lista | `musics add -f lista.csv` | Importa CSV, TXT ou YAML. |
| Buscar pelo título | `musics find` | Pede o nome da faixa e oferece o download. |
| Buscar faixas de um álbum | `musics find album` | Lista as faixas e oferece baixá-las ou salvar os links em CSV. |
| Buscar uma lista e escolher versões | `musics find -f lista.txt --review` | Permite comparar as versões no navegador e salva as escolhas em `lista_find.csv`. |
| Retomar a primeira pendência | `musics -r` | Usa a primeira faixa da fila. |
| Retomar a fila inteira | `musics -r -f` | Retoma as pendências em `downloads/retomada.json`. |
| Retomar um arquivo específico | `musics -r -f lista.csv` | Aceita CSV, TXT, YAML ou um arquivo de retomada JSON. |
| Remover faixas | `musics rm` ou `musics rm -f lista.csv` | Mostra os áudios encontrados e pede confirmação. |

| Flag curta | Flag longa | Uso |
| --- | --- | --- |
| `-f [ARQUIVO]` | `--file [ARQUIVO]` | Lê uma lista em `add`, `find` ou `rm`. Sem caminho, pergunta pelo arquivo. Em `-r -f`, usa a fila padrão. |
| `-de PASTA` | `--destination PASTA` | Define a pasta base para baixar, retomar ou remover. |
| `-dl N` | `--downloads N` | Define quantos downloads podem rodar ao mesmo tempo. No `find`, limita também as buscas. |
| `-c N` | `--conversions N` | Define quantas conversões podem rodar ao mesmo tempo. |
| | `--review` | Em `find`, permite escolher a versão de cada faixa. |
| | `--details` | Em `update`, exibe a saída do Git e do pipx em tempo real. |
| `-y` | `--yes` | Confirma a operação automaticamente. Use com cuidado em `rm`. Não combina com `--review`. |
| `-dg` · `-v` · `-r` | `--diagnose` · `--validate` · `--resume` | Formas longas das operações principais. |
| `-h` | `--help` | Mostra a ajuda geral ou a do subcomando. |

<details>
<summary>Exemplos para copiar</summary>

```bash
# Baixar uma lista com concorrência reduzida
musics add -f lista.csv -dl 3 -c 1

# Buscar e revisar uma lista antes de baixar
musics find -f lista.txt --review -dl 3

# Retomar pendências usando outro destino
musics -r -f -de ./audio

# Consultar a ajuda
musics -h
musics find -h
```

</details>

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

Como alternativa, se preferir manter o executável do yt-dlp instalado separadamente, use os comandos abaixo **em vez** da instalação com `--include-deps`:

```bash
pipx install .
pipx install "yt-dlp[default]"
yt-dlp --version
```

Nessa alternativa, atualize o executável com `pipx upgrade yt-dlp`. Evite misturar os dois métodos para não criar conflitos entre executáveis com o mesmo nome.

O extra `[default]` inclui as dependências Python recomendadas pelo yt-dlp, incluindo os componentes EJS; `ffmpeg`/`ffprobe` e o runtime JavaScript precisam ser instalados separadamente. Se o runtime for Node em vez de Deno, configure-o conforme a [documentação oficial de EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS).

Referências: [instalação oficial do yt-dlp](https://github.com/yt-dlp/yt-dlp/wiki/Installation) e [exposição de comandos das dependências pelo pipx](https://pipx.pypa.io/stable/how-to/expose-apps.html).

### Atualizar pelo GitHub

Com o clone em `~/Programas/MusicDownloads`, atualize o aplicativo de qualquer diretório:

```bash
musics update
```

Em um terminal interativo, o comando usa a mesma barra roxa de progresso dos downloads. Ela chega a 50% quando o Git termina e a 100% quando o pipx conclui a instalação. Para acompanhar a saída do Git e do pipx em tempo real, use `musics update --details`.

Se sua instalação ainda não reconhece o comando, execute uma vez:

```bash
bash ~/Programas/MusicDownloads/atualizar.sh
```

O comando chama `atualizar.sh`, que executa `git pull --ff-only` na branch configurada no clone e reinstala o aplicativo e suas dependências com pipx. Rode sem `sudo`. Se houver alterações locais em arquivos versionados ou se as branches tiverem divergido, a atualização para antes da instalação. Se a instalação falhar, execute o comando novamente para tentar reinstalar o checkout já atualizado. Em clones em outro caminho, execute `./atualizar.sh` na raiz do clone. O script também aceita `./atualizar.sh --details`.

### Distribuir pelo APT no Ubuntu

Para instalar com `apt install remessa-musicas` e receber novas versões via `apt upgrade`, o projeto precisa publicar um pacote Debian versionado em um repositório APT assinado, como um PPA no Launchpad. Um arquivo `.deb` avulso pode ser instalado com `sudo apt install ./remessa-musicas.deb`, mas as atualizações pelo APT dependem de um repositório configurado que publique as versões seguintes.

O empacotamento pode usar `debhelper` e `pybuild` para instalar os comandos `music` e `musics`. As dependências devem ser declaradas no pacote e verificadas por versão do Ubuntu, em especial Python 3.11+ e o yt-dlp recente exigido pelo projeto. Cada release precisa incrementar a versão do pacote para que o APT ofereça a atualização.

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

Para escolher a versão manualmente, use `musics find --review` ou `musics find -f lista.csv --review`. O terminal lista até 15 vídeos por faixa. As correspondências por título e artista aparecem primeiro, seguidas pelos demais resultados da busca. Cada opção mostra título, link e, quando disponíveis, canal, duração e visualizações. Abra os links no navegador para ouvir as versões. Digite o número da que você quer, pressione Enter para selecionar a primeira ou digite `0` para pular a faixa. No modo por arquivo, o CSV salva o link escolhido e marca as faixas puladas. A confirmação de download vem depois da revisão.

### Buscar faixas de um álbum

```bash
musics find album
```

Digite o nome do álbum, como `2 é Demais`. Use `Artista - Álbum` para refinar a busca. O comando procura playlists públicas no YouTube e lista no terminal as faixas disponíveis na ordem da playlist, com o link de cada vídeo para abrir no navegador.

Depois da lista, escolha `1` para baixar as faixas disponíveis, `2` para salvar os links em um CSV na pasta atual ou `0` para sair. O CSV mantém a ordem das faixas e pode ser usado depois com `musics add -f`.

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

Ao interromper com Ctrl+C, arquivos temporários são descartados. `musics -r ARQUIVO` baixa novamente os itens ainda não concluídos. A publicação do arquivo final ocorre depois da conversão. Atualizações da plataforma, indisponibilidade de vídeos e restrições de acesso podem causar falhas individuais.

### Adição interativa e importação de listas

Execute `musics add` e informe o nome da pasta (álbum) e o link do YouTube. O yt-dlp consulta o título, o artista e, quando disponível para MP3, a miniatura. O arquivo sai como `1 - Nome da música - Artista.mp3`. Em cada pasta, o programa usa o primeiro número disponível. Uma lista de 59 faixas em uma pasta vazia reserva os números de 1 a 59 na ordem da lista. Uma faixa pendente mantém sua posição quando o link é corrigido, mesmo se for baixada depois das outras. O formato padrão é MP3 a 192 kb/s.

A padronização remove marcadores como “Official Video”, “Clipe Oficial” e “Lyrics” e normaliza espaços. Preserva indicações como “Ao vivo” e “Acústico” e coloca participações junto ao artista. Se não houver artista nos dados nem no título do vídeo, o arquivo usa “Artista desconhecido”. O MP3 recebe as tags e a miniatura como capa quando ela puder ser incorporada.

O formato `original` preserva o contêiner de áudio obtido, como `.webm` ou `.m4a`. Nos demais formatos, a conversão pode perder qualidade. Um bitrate maior não recupera detalhes ausentes da fonte.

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

## Concorrência na prática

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
| Baixar no perfil sugerido | `-dl 5 -c 2` | Sobreposição entre downloads e conversões. |
| Computador pouco responsivo | `-dl 3 -c 1` | Uso de CPU, fila de conversão e resposta de outros aplicativos. |
| Buscas ou downloads com falhas | `-dl 2` | Tempo de espera, falhas e novas tentativas nos logs. |

No terminal interativo, Enter aceita os valores sugeridos. A base é **5 downloads e 2 conversões**, ou os valores salvos no YAML ou na fila de retomada. As flags substituem esses valores. Com `-y` ou entrada redirecionada, o programa pula as perguntas de concorrência.

Durante o processamento, a barra mostra `D` e `C`, com as tarefas ativas em cada etapa em relação ao limite escolhido. A porcentagem acompanha faixas encerradas, incluindo sucessos e falhas. Saídas redirecionadas e `TERM=dumb` usam mensagens simples. `NO_COLOR=1` desativa as cores, e terminais sem Unicode recebem caracteres ASCII.

### Roteiro de estudo

| Conceito | Onde observar no projeto | Leitura |
| --- | --- | --- |
| Corrotinas e tarefas | `execute` usa `create_task` para iniciar cada faixa e `as_completed` para registrar os resultados conforme terminam. | [Corrotinas e tarefas](https://docs.python.org/3.11/library/asyncio-task.html) |
| Limites de concorrência | `run_song` espera uma vaga no semáforo de download ou de conversão. `search_songs` limita as buscas da mesma forma. | [Semáforos no asyncio](https://docs.python.org/3.11/library/asyncio-sync.html#semaphore) |
| Processos externos e cancelamento | `process` aguarda cada subprocesso. Ao cancelar a tarefa ou atingir o prazo, encerra o processo e libera a vaga. | [Subprocessos assíncronos](https://docs.python.org/3.11/library/asyncio-subprocess.html) |
| Ordem estável com tarefas concorrentes | `assign_indexes` reserva os índices antes da execução. Faixas resolvidas em momentos diferentes preservam a numeração atribuída. | [Reserva de índices](src/remessa_musicas/processing/state.py) |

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

## Como contribuir

1. No GitHub, crie um fork do `IrlanS0/MusicDownloads` na sua conta. [Criar um fork](https://github.com/IrlanS0/MusicDownloads/fork)
2. Clone o seu fork e crie uma branch para a mudança. Substitua `SEU_USUARIO` pelo seu nome de usuário no GitHub.

   ```bash
   git clone https://github.com/SEU_USUARIO/MusicDownloads.git
   cd MusicDownloads
   git switch -c minha-contribuicao
   ```

3. Faça as alterações e rode os testes em um ambiente virtual com Python 3.11 ou superior.

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -e .
   python -m unittest discover -s tests
   ```

4. Adicione ao commit os arquivos que você alterou e envie a branch para o seu fork. Ajuste o caminho e a mensagem do exemplo.

   ```bash
   git add -- caminho/do/arquivo
   git commit -m "Descreve a mudança"
   git push -u origin minha-contribuicao
   ```

5. No GitHub, abra um **pull request** da branch do seu fork para a branch `main` de `IrlanS0/MusicDownloads`. Explique o que mudou, por quê e como você testou. Se houver uma issue relacionada, inclua o número para facilitar a revisão.
