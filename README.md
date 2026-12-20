# MusicDownloads — baixe músicas do YouTube pelo terminal

O MusicDownloads baixa o áudio de vídeos do YouTube e organiza as faixas por álbum no Ubuntu. Você pode colar os links que já tem ou buscar uma música pelo título e escolher a versão que quer ouvir. O programa usa yt-dlp e FFmpeg para salvar o áudio em MP3.

**[Site do MusicDownloads](https://irlans0.github.io/MusicDownloads/)** · **[Instalar no Ubuntu](docs/instalacao.md)** · **[Baixar a primeira faixa](docs/uso.md#primeiro-download)** · **[Consultar os comandos](docs/comandos.md)**

## Instalar e atualizar

Com os pré-requisitos do Ubuntu instalados, execute `bash instalar.sh` na raiz do clone. Depois, use `musics update` de qualquer pasta. [Pré-requisitos e instalação](docs/instalacao.md)

## Do link à pasta de músicas

Imagine que você quer guardar duas gravações da sua banda. Informe o álbum uma vez, cole o link de cada vídeo e pressione Enter em uma linha vazia para começar. O MusicDownloads numera as faixas na ordem dos links. Se uma delas falhar, você pode retomá-la depois na posição reservada. [Passo a passo para vários links](docs/uso.md#vários-links-no-mesmo-álbum)

Em uma pasta de álbum nova, duas faixas da banda ficariam assim.

```text
Ensaio de sábado/
├── 1 - Passagem de som - Minha Banda.mp3
└── 2 - Último acorde - Minha Banda.mp3
```

Com `musics find mix`, você pode buscar uma playlist pelo nome ou colar o link de um Mix do YouTube. Confira a seleção no terminal e baixe um MP3 por faixa ou salve os links em CSV. [Como baixar um mix](docs/uso.md#buscar-e-baixar-mixes-e-playlists)

Também dá para importar listas CSV ou TXT e procurar as faixas de um álbum. [Guia de uso](docs/uso.md)

Use o MusicDownloads para conteúdo próprio ou que você tenha autorização para baixar, respeitando os direitos do titular e os termos da plataforma.

[Documentação completa](docs/README.md) · [Versões e downloads](https://github.com/IrlanS0/MusicDownloads/releases) · [Como contribuir](docs/contribuir.md) · [Licença MIT](LICENSE)
