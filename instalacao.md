# Instalação no Ubuntu/Linux

[Voltar ao README](../README.md) · [Comandos e flags](comandos.md)

## Pré-requisitos

O MusicDownloads requer Git, Python 3.11 ou mais recente, pipx, FFmpeg e FFprobe. No Ubuntu, o pacote `ffmpeg` fornece os dois executáveis de áudio.

```bash
sudo apt update
sudo apt install git python3 ffmpeg pipx
python3 --version
pipx ensurepath
```

Abra um novo terminal para o PATH atualizado entrar em vigor. Se a versão exibida for anterior ao Python 3.11, instale um interpretador compatível e defina `PIPX_DEFAULT_PYTHON` com seu caminho absoluto no ambiente do terminal usado para instalar e atualizar.

Para suporte completo ao YouTube, instale um runtime JavaScript compatível com o EJS. O projeto yt-dlp recomenda o Deno. [Configuração do runtime e do EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS)

## Instalar uma versão publicada

Para usar `musics find mix`, siga as instruções de [instalação pelo clone](#clonar-e-instalar). O pacote publicado na versão 0.1.0 é anterior a esse comando.

Para instalar uma versão específica, baixe o arquivo `.whl` na seção **Assets** da release. Abra um terminal na pasta onde salvou o arquivo. Para a versão 0.1.0, execute os comandos abaixo. [Baixar a versão mais recente](https://github.com/IrlanS0/MusicDownloads/releases/latest)

```bash
pipx install --include-deps ./remessa_musicas-0.1.0-py3-none-any.whl
musics -dg
```

Para atualizar por esse método, baixe o novo wheel e execute `pipx install --force --include-deps` seguido do caminho do arquivo. Se preferir acompanhar a branch `main` com `musics update`, escolha a instalação por clone abaixo.

## Clonar e instalar

No terminal, entre na pasta onde deseja guardar o projeto e execute os comandos abaixo.

```bash
git clone https://github.com/IrlanS0/MusicDownloads.git
cd MusicDownloads
bash instalar.sh
yt-dlp --version
musics -dg
```

Com as dependências disponíveis, siga para o [primeiro download](uso.md#primeiro-download).

## yt-dlp

O instalador usa `pipx install --force --include-deps .` para instalar o projeto e sua dependência `yt-dlp[default]`. A opção `--include-deps` expõe o executável `yt-dlp` no terminal para que o MusicDownloads possa chamá-lo como processo externo.

Se você já instalou o projeto com `pipx install .` e o diagnóstico informa que `yt-dlp` está ausente, execute novamente na raiz do projeto.

```bash
bash instalar.sh
yt-dlp --version
musics -dg
```

Para atualizar apenas o yt-dlp dentro do ambiente do projeto, execute o comando abaixo.

```bash
pipx runpip remessa-musicas install --upgrade "yt-dlp[default]"
yt-dlp --version
```

Para instalar o executável do yt-dlp em seu próprio ambiente pipx, siga esta opção desde a primeira instalação.

```bash
pipx install .
pipx install "yt-dlp[default]"
yt-dlp --version
```

Nesse caso, atualize o executável com `pipx upgrade yt-dlp` e reinstale o MusicDownloads com `git pull --ff-only` seguido de `pipx install --force .` na raiz do clone. Escolha um método por instalação para evitar conflitos entre executáveis com o mesmo nome.

O extra `[default]` instala as dependências Python recomendadas pelo yt-dlp, incluindo os componentes EJS. Instale o runtime JavaScript pelo procedimento nos pré-requisitos acima.

[Instalação oficial do yt-dlp](https://github.com/yt-dlp/yt-dlp/wiki/Installation) · [Exposição de comandos das dependências pelo pipx](https://pipx.pypa.io/stable/how-to/expose-apps.html)

## Atualizar pelo GitHub

Se você instalou com `--include-deps` e manteve o clone no computador, atualize de qualquer diretório com o comando abaixo.

```bash
musics update
```

Em um terminal interativo, o comando usa a mesma barra roxa de progresso dos downloads. Ela chega a 50% quando o Git termina e a 100% quando o pipx conclui a instalação. Para acompanhar a saída do Git e do pipx em tempo real, use `musics update --details`.

Ao instalar pelo script, o pip registra o caminho do clone nos metadados do pacote. De qualquer outra pasta, `musics update` usa esse caminho diretamente. Dentro de um clone do projeto, o comando atualiza aquele clone. Se mover ou renomear a pasta, execute `bash instalar.sh` nela uma vez para registrar o novo caminho.

Para atualizar uma instalação antiga que ainda exige o caminho fixo, entre na raiz do clone e execute o script diretamente.

```bash
bash atualizar.sh
```

O comando chama `atualizar.sh`, que executa `git pull --ff-only` na branch configurada no clone e reinstala o aplicativo e suas dependências com pipx. Rode sem `sudo`. Se houver alterações locais em arquivos versionados ou se as branches tiverem divergido, a atualização para antes da instalação. Se a instalação falhar, execute o comando novamente para tentar reinstalar o checkout já atualizado.

Use `bash atualizar.sh --details` para acompanhar a saída completa.
