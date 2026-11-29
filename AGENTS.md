# Contexto do projeto: gerenciador de downloads de audio

## Objetivo

Construir um aplicativo de terminal em Python que leia uma remessa YAML, processe URLs de midia autorizada pelo usuario, extraia/converta o audio e organize os arquivos em uma pasta definida na remessa.

O programa deve ser um orquestrador robusto de ferramentas locais. Nao automatizar sites conversores, paginas com anuncios, redirecionamentos ou desafios de navegador.

## Escopo inicial

- Plataforma primaria: Ubuntu/Linux.
- Interface: terminal interativo.
- Entrada: arquivo YAML padronizado.
- Provedor inicial: `yt-dlp`, executado como processo separado.
- Conversao: binarios `ffmpeg` e `ffprobe`, executados como processos separados.
- Interface de terminal: preferencialmente Rich.
- CLI: argparse ou Typer, escolhendo uma unica opcao durante a implementacao.
- Comandos planejados:
  - `music add` / `musics add`: coleta album e URL e consulta os metadados da faixa pelo yt-dlp.
  - `music rm` / `musics rm`: pergunta album e nome para remover audio; `rm -f [arquivo]` aceita CSV/TXT/YAML com URLs opcionais. Mostrar arquivos e confirmar antes de excluir (ou usar -y); nao seguir links simbolicos, nao excluir pastas/logs/outros tipos de arquivo. Flags de concorrencia aceitas por compatibilidade, sem efeito na exclusao sequencial.
  - `music add -f <arquivo>`: importa faixas agrupadas por album. O nome e opcional em CSV, TXT e YAML e serve como reserva se a consulta nao fornecer titulo. `-f` sem argumento pergunta o caminho.
  - `musics find`: busca uma faixa por nome via yt-dlp e oferece baixar. Com `-f <arquivo>`, le nomes em TXT/CSV e grava `<nome>_find.csv` ao lado da lista, preservando a ordem e sinalizando buscas sem link. Escolher o resultado compativel mais visto entre ate 15 candidatos. Enter confirma o download e o album e solicitado apos aceitar.
  - `musics -dg` / `musics --diagnose`
  - `musics -v <remessa.yaml>` / `musics --validate <remessa.yaml>`
  - `music add -f <remessa.yaml>` / `musics add --file <remessa.yaml>`
  - `musics -r <remessa.yaml>` / `musics --resume <remessa.yaml>`
  - `musics -r`: retoma a primeira faixa da fila automatica `downloads/retomada.json`.
  - `musics -r -f [arquivo]`: retoma toda a fila padrao, uma fila JSON indicada ou uma lista CSV/TXT/YAML indicada.
- Flags auxiliares: `-de`/`--destination`, `-y`/`--yes`, `-h`/`--help`.
- Usar -f/--file em vez de -dir/--directory. Remover -d/--download; baixar remessas com add -f, incluindo YAML.
- Comandos em ingles; mensagens e ajuda em portugues. YAML permanece em portugues.
- Aceitar variantes de flags com um/dois hifens, maiusculas e hifens tipograficos. Sugerir flags proximas para erros de escrita sem executar a sugestao automaticamente. Manter valores/caminhos intactos, rejeitar abreviacoes e flags combinadas e explicar ausencia de argumento/conflitos em portugues.
- Mostrar spinner Unicode, barra magenta, contagem de faixas processadas, sucessos/falhas, downloads/conversoes ativos e tempo decorrido. Adaptar a largura; porcentagem por faixas encerradas, incluindo falhas. Restaurar cursor ao concluir/cancelar; desativar animacao em saida redirecionada e TERM=dumb, respeitar NO_COLOR e oferecer ASCII sem Unicode.
- Salvar audio em pasta de Musicas padrao do SO, mais subpasta por album. Uma remessa YAML pode definir varios albuns em `albuns: [{nome, musicas: [{nome, url}]}]`. Logs e estado ficam no `downloads/<identificador-da-remessa>` do diretorio de trabalho; conservar tres sessoes recentes de logs, preservando `resultado.json` para retomada.
- Quando uma faixa tiver o mesmo nome de outra no mesmo album, avisar e manter apenas a primeira ocorrencia; albuns diferentes podem conter nomes de faixa iguais.
- Verificar links repetidos por album, mantendo apenas a primeira faixa mesmo com nomes diferentes. Comparar o ID do video nas formas watch/youtu.be/shorts/embed/live, ignorando parametros extras; verificar novamente antes do download e apos edicao de URLs na retomada. Permitir o mesmo video em albuns diferentes.
- Consultar titulo, artista e miniatura com yt-dlp. Salvar faixas novas no padrao `Indice - Musica - Artista`, numerado por pasta, sem marcadores promocionais e com versoes e participacoes preservadas. Incorporar a miniatura ao MP3 quando possivel. Guardar titulos ausentes na fila com o indice reservado e pedir o titulo na retomada interativa se a nova consulta falhar.
- Adicionar comentario breve antes de cada funcao explicando sua finalidade.

## Formato preliminar da remessa

```yaml
formato: "mp3"
qualidade: 320

execucao:
  downloads_simultaneos: 5
  conversoes_simultaneas: 2
  tentativas: 3
  intervalo_tentativas: 3

albuns:
  - nome: "Album 1"
    musicas:
      - nome: "Musica 01"
        url: "https://www.youtube.com/watch?v=..."
  - nome: "Album 2"
    musicas:
      - nome: "Musica 02"
        url: "https://www.youtube.com/watch?v=..."
```

O teto de concorrencia e max(1, floor(processadores logicos disponiveis * 0.75)), considerando afinidade quando possivel. Perguntar downloads/conversoes no terminal interativo; permitir -dl/--downloads e -c/--conversions. Padroes 5/2 adaptados ao teto; configuracoes salvas acima do teto sao reduzidas com aviso e novas escolhas fora do limite sao rejeitadas. Com -y ou stdin redirecionado nao perguntar. Exibir limites escolhidos no resumo e na barra. Isso limita tarefas, sem garantir um percentual exato de CPU.

## Pipeline e concorrencia

Usar duas filas independentes:

1. Validar remessa e itens.
2. Enfileirar itens validos para download.
3. Executar downloads conforme o limite escolhido.
4. Ao terminar cada download, enfileirar o arquivo para conversao.
5. Executar conversoes conforme o limite escolhido.
6. Mover o resultado concluido para a pasta final e registrar o resultado.

Controlar os dois limites separadamente com `asyncio.Semaphore` e um semaforo compartilhado com o teto global. Manter fragmentos simultaneos do yt-dlp em 1 e limitar threads do FFmpeg para decodificacao, codificacao e filtros.

Uma falha individual nao deve cancelar toda a remessa. Implementar novas tentativas com espera progressiva, registro do erro e possibilidade de retomada.

Persistir pendencias em `downloads/retomada.json` antes de iniciar o processamento e atualizar a cada resultado. Preservar falhas e interrupcoes, remover sucessos e conservar itens de outras remessas. Cada faixa guarda album, nome, URL, configuracoes, formato, qualidade, destino e diretorio de estado para retomada.

Validar links diretos de vídeo antes de chamar yt-dlp. Após concluir as faixas válidas, oferecer troca de links inválidos ou com falha de download. Guardar as faixas adiadas na fila, manter o índice e a identidade original ao corrigir o link e tentar apenas as faixas corrigidas. Com -y, guardar sem perguntar. Usar 45 s para metadados e 300 s por tentativa de download. Arquivos CSV/TXT/YAML originais permanecem intactos.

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
- Respeitar limites escolhidos por etapa e o teto global de 75% dos processadores disponiveis.
- Continuar apos falhas individuais.
- Produzir nomes seguros e resultados deterministas.
- Gerar relatorio final de concluidos, ignorados e falhos.
- Retomar uma remessa interrompida sem repetir arquivos concluidos.
- Explicar claramente falhas de URL, dependencia, rede, conversao e armazenamento.
