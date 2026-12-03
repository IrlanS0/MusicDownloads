# Contexto do projeto: gerenciador de downloads de audio

## Objetivo

Construir um aplicativo de terminal em Python que leia listas CSV ou TXT, processe URLs de midia autorizada pelo usuario, extraia/converta o audio e organize os arquivos em pastas por album.

O programa deve ser um orquestrador robusto de ferramentas locais. Nao automatizar sites conversores, paginas com anuncios, redirecionamentos ou desafios de navegador.

## Escopo inicial

- Plataforma primaria: Ubuntu/Linux.
- Interface: terminal interativo.
- Entrada: cadastro interativo ou listas CSV e TXT.
- Provedor inicial: `yt-dlp`, executado como processo separado.
- Conversao: binarios `ffmpeg` e `ffprobe`, executados como processos separados.
- Interface de terminal: preferencialmente Rich.
- CLI: argparse ou Typer, escolhendo uma unica opcao durante a implementacao.
- Comandos planejados:
  - `music add` / `musics add`: pergunta o album e o link de uma faixa e consulta os metadados pelo yt-dlp.
  - `musics add -re` / `musics add --repeat`: pergunta o album uma vez e recebe um link por linha. Enter em uma linha vazia encerra a coleta. Processar todos os links em uma remessa na ordem informada. Encerrar sem baixar se a lista estiver vazia. Rejeitar o uso de `-re` com `-f`.
  - `music rm` / `musics rm`: pergunta album e nome para remover audio; `rm -f [arquivo]` aceita CSV/TXT com URLs opcionais. Mostrar arquivos e confirmar antes de excluir (ou usar -y); nao seguir links simbolicos, nao excluir pastas/logs/outros tipos de arquivo. Flags de concorrencia aceitas por compatibilidade, sem efeito na exclusao sequencial.
  - `musics rm --cache` limpa os arquivos da pasta de estado apos confirmacao, preservando a estrutura de pastas. `-y` dispensa a confirmacao. `-F` ou `--force` exclui a pasta de estado inteira sem perguntar. Limitar a limpeza a pasta de estado do aplicativo, sem seguir links simbolicos.
  - `music add -f <arquivo>`: importa faixas agrupadas por album. O nome e opcional em CSV e TXT e serve como reserva se a consulta nao fornecer titulo. `-f` sem argumento pergunta o caminho.
  - `musics find`: busca por nome via yt-dlp e oferece baixar. Com `-f <arquivo>`, le TXT/CSV e grava `<nome>_find.csv` ao lado da lista, preservando a ordem e sinalizando buscas sem link. Usar o album de cada linha do CSV ou o nome da lista sem extensao. A busca avulsa solicita o album apos confirmar o download. Escolher o resultado compativel mais visto entre ate 15 candidatos. Enter confirma.
  - `musics -dg` / `musics --diagnose`
  - `musics -v <lista.csv>` / `musics --validate <lista.csv>`
  - `musics -r`: retoma a primeira faixa da fila automatica `retomada.json` na pasta de estado.
  - `musics -r -f [arquivo]`: retoma toda a fila padrao, uma fila JSON indicada ou uma lista CSV/TXT indicada.
- Flags auxiliares: `-de`/`--destination`, `-y`/`--yes`, `-h`/`--help`.
- Usar -f/--file em vez de -dir/--directory. Remover -d/--download; baixar remessas com add -f.
- Comandos em ingles; mensagens e ajuda em portugues.
- Aceitar variantes de flags com um/dois hifens, maiusculas e hifens tipograficos. Sugerir flags proximas para erros de escrita sem executar a sugestao automaticamente. Manter valores/caminhos intactos, rejeitar abreviacoes e flags combinadas e explicar ausencia de argumento/conflitos em portugues.
- Mostrar spinner Unicode, barra magenta, contagem de faixas processadas, sucessos/falhas, downloads/conversoes ativos e tempo decorrido. Adaptar a largura; porcentagem por faixas encerradas, incluindo falhas. Restaurar cursor ao concluir/cancelar; desativar animacao em saida redirecionada e TERM=dumb, respeitar NO_COLOR e oferecer ASCII sem Unicode.
- Salvar audio em pasta de Musicas padrao do SO, mais subpasta por album. Uma lista pode incluir faixas de varios albuns. Guardar logs e estado por remessa em `~/.local/state/musicdownloads/` ou em `$XDG_STATE_HOME/musicdownloads/` se a variavel indicar um caminho absoluto. Conservar tres sessoes recentes de logs e preservar `resultado.json` para retomada. Ao retomar a fila padrao, importar os dados legados reconhecidos de `downloads/` no diretorio atual e mesclar suas pendencias com as da fila atual. Preservar arquivos alheios a migracao.
- Quando uma faixa tiver o mesmo nome de outra no mesmo album, avisar e manter apenas a primeira ocorrencia; albuns diferentes podem conter nomes de faixa iguais.
- Verificar links repetidos por album, mantendo apenas a primeira faixa mesmo com nomes diferentes. Comparar o ID do video nas formas watch/youtu.be/shorts/embed/live, ignorando parametros extras; verificar novamente antes do download e apos edicao de URLs na retomada. Permitir o mesmo video em albuns diferentes.
- Consultar titulo, artista e miniatura com yt-dlp. Salvar faixas novas no padrao `Indice - Musica - Artista`, numerado por pasta, sem marcadores promocionais e com versoes e participacoes preservadas. Incorporar a miniatura ao MP3 quando possivel. Guardar titulos ausentes na fila com o indice reservado e pedir o titulo na retomada interativa se a nova consulta falhar.
- Adicionar comentario breve antes de cada funcao explicando sua finalidade.

## Formatos de entrada

Para importar faixas, o CSV usa o cabecalho `album,url` e aceita a coluna opcional `nome`. No TXT, cada linha usa `album | URL` ou `album | nome | URL`.

Definir a concorrencia apenas pelas flags `-dl`/`--downloads` e `-c`/`--conversions`, inclusive na retomada. Na ausencia da flag, usar 5 downloads ou buscas e 2 conversoes, sem perguntar no terminal. Aceitar qualquer inteiro positivo, inclusive acima do numero de processadores. Em `find`, usar `-dl` para buscas e downloads. Aceitar filas de retomada antigas, ignorando os campos legados de concorrencia. Exibir os limites no resumo e na barra.

## Pipeline e concorrencia

Usar duas filas independentes:

1. Validar remessa e itens.
2. Enfileirar itens validos para download.
3. Executar downloads conforme o limite escolhido.
4. Ao terminar cada download, enfileirar o arquivo para conversao.
5. Executar conversoes conforme o limite escolhido.
6. Mover o resultado concluido para a pasta final e registrar o resultado.

Controlar cada etapa separadamente com `asyncio.Semaphore`. Manter fragmentos simultaneos do yt-dlp em 1 e limitar threads do FFmpeg para decodificacao, codificacao e filtros.

Uma falha individual nao deve cancelar toda a remessa. Implementar novas tentativas com espera progressiva, registro do erro e possibilidade de retomada.

Persistir pendencias em `retomada.json` na pasta de estado antes de iniciar o processamento e atualizar a cada resultado. Preservar falhas e interrupcoes, remover sucessos e conservar itens de outras remessas. Cada faixa guarda album, nome, URL, configuracoes, formato, qualidade, destino e diretorio de estado para retomada.

Validar links diretos de vídeo antes de chamar yt-dlp. Após concluir as faixas válidas, oferecer troca de links inválidos ou com falha de download. Guardar as faixas adiadas na fila, manter o índice e a identidade original ao corrigir o link e tentar apenas as faixas corrigidas. Com -y, guardar sem perguntar. Usar 45 s para metadados e 300 s por tentativa de download. Arquivos CSV/TXT originais permanecem intactos.

## Comportamento de download

Receber uma URL nao significa que o download sempre funcionara. O programa deve tentar processa-la e apresentar um resultado explicito. Possiveis impedimentos incluem:

- URL invalida ou video removido/privado;
- restricao de idade, regiao ou autenticacao;
- transmissao ao vivo ainda nao finalizada;
- indisponibilidade temporaria ou limitacao de requisicoes;
- mudancas no site que exijam uma atualizacao do `yt-dlp`;
- ausencia/incompatibilidade de `ffmpeg`, `ffprobe`, runtime JavaScript ou demais dependencias;
- formato ou fluxo de audio indisponivel;
- falta de espaco ou permissao de escrita.

O fluxo esperado para uma URL valida e acessivel e: obter o melhor fluxo de audio disponivel, salvar em area temporaria, converter para o formato solicitado e somente entao publicar o arquivo final. Nao prometer qualidade inexistente: converter uma fonte de menor qualidade para MP3 320 kbps nao melhora o audio original.

## Robustez

- Usar APIs/parametros estaveis do `yt-dlp` ou subprocessos com lista de argumentos; nunca concatenar comandos de shell.
- Nao depender do texto exato da saida humana do `yt-dlp` quando houver saida estruturada ou codigo de retorno.
- Manter downloads parciais e temporarios fora da pasta final.
- Publicar o arquivo final por movimentacao atomica quando possivel.
- Sanitizar nomes e impedir caminhos absolutos, `..` e escape da pasta de destino.
- Evitar sobrescrita silenciosa e detectar duplicatas.
- Verificar previamente versoes e disponibilidade das dependencias.
- Registrar sucesso, falha, tentativa, duracao, arquivo final e versoes das ferramentas.
- Permitir atualizacao independente do `yt-dlp` e do `ffmpeg`.
- Nunca executar arquivos baixados.
- Nao implementar contorno de DRM, controles de acesso, CAPTCHA ou bloqueios de seguranca.

## Uso autorizado

O fato de uma URL ser tecnicamente processavel nao comprova autorizacao. O usuario deve usar o programa somente em conteudo proprio, dominio publico, conteudo com licenca apropriada ou quando possuir permissao aplicavel.

Antes da primeira execucao, mostrar uma confirmacao informativa. Essa confirmacao nao substitui autorizacao e nao deve ser tratada como mecanismo juridico.

## Distribuicao

O programa podera ser compartilhado sem incluir musicas ou listas de links. A primeira distribuicao deve priorizar um pacote Python instalavel via `pipx`, com `pyproject.toml`, README, licenca e diagnostico de dependencias.

Inicialmente, nao empacotar tudo em um executavel unico. Manter `yt-dlp` e `ffmpeg` atualizaveis separadamente reduz fragilidade. Se binarios de terceiros forem incluidos no futuro, revisar e distribuir as licencas correspondentes.

## Fora do escopo inicial

- Automacao de sites conversores.
- Interface grafica.
- Windows e macOS como plataformas oficialmente suportadas.
- Download de playlists inteiras.
- Contorno de autenticacao, DRM ou restricoes da plataforma.
- Inclusao de audio protegido, cookies ou credenciais no repositorio.

## Criterios da primeira versao

- Validar uma remessa antes de iniciar.
- Pedir confirmacao interativa.
- Respeitar as quantidades escolhidas pelo usuario para cada etapa.
- Continuar apos falhas individuais.
- Produzir nomes seguros e resultados deterministas.
- Gerar relatorio final de concluidos, ignorados e falhos.
- Retomar uma remessa interrompida sem repetir arquivos concluidos.
- Explicar claramente falhas de URL, dependencia, rede, conversao e armazenamento.
