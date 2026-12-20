"""Textos compartilhados e apresentação dos blocos de informação da CLI."""

import sys

from .terminal import log_message, print_message, song


ALBUM_PROMPT = "Nome do álbum: "
FILE_PROMPT = "Caminho do arquivo CSV ou TXT: "
AUTHORIZE_DOWNLOAD = "Você tem autorização para baixar esses itens e deseja continuar? [s/N] "
CANCELLED = "Cancelado."
MISSING_YT_DLP = "yt-dlp não encontrado. Consulte 'musics -dg'."


# Expõe as falhas dos comandos com o mesmo rótulo e na saída de diagnóstico.
def show_error(error):
    print_message("Erro: ", error, role="error", file=sys.stderr)


# Agrupa o tamanho da remessa, o formato e a pasta usada no download ou na retomada.
def show_batch_summary(manifest, destination):
    albums = len(manifest["albums"])
    tracks = len(manifest["songs"])
    album_count = "1 álbum" if albums == 1 else f"{albums} álbuns"
    track_count = "1 faixa" if tracks == 1 else f"{tracks} faixas"
    print_message("Remessa", role="heading", section=True)
    print_message(f"  {album_count} · {track_count} · {manifest['format'].upper()}")
    print_message("  Destino: ", destination)


# Encerra a remessa com o resultado e os caminhos usados para diagnóstico e retomada.
def show_batch_result(completed, failed, report, session, retry_file=None):
    log_message(f"Resultado: {completed} concluídos, {failed} falhos.",
                role="error" if failed else "success", section=True)
    log_message(f"  Relatório: {report}", role="detail")
    log_message(f"  Logs da sessão: {session}", role="detail")
    if retry_file is not None:
        log_message("Pendências", role="heading", section=True)
        log_message(f"  Retomada: {retry_file} — use 'musics -r' ou 'musics -r -f'.", role="detail")


# Mostra a playlist e as faixas na ordem em que aparecerão no álbum.
def show_playlist(title, url, tracks, kind):
    label = "Mix" if kind == "mix" else "Álbum"
    print_message(f"{label} encontrado: ", title, role="heading", section=True)
    print_message(url)
    for number, (name, link) in enumerate(tracks, 1):
        print_message(f"{number}. ", song(name), " — ", link, section=(number == 1))


# Apresenta cada versão com os metadados disponíveis e o link para ouvir.
def show_versions(name, matches):
    print_message("Versões de ", song(name), role="heading", section=True)
    for number, match in enumerate(matches, 1):
        details = []
        if match["channel"]:
            details.append(str(match["channel"]))
        duration = match["duration"]
        if isinstance(duration, (int, float)) and 0 < duration < float("inf"):
            minutes, seconds = divmod(int(duration), 60)
            details.append(f"{minutes}:{seconds:02d}")
        if match["visualizacoes"] is not None:
            details.append(f"{match['visualizacoes']} visualizações")
        print_message(f"  {number}. ", song(match["titulo_encontrado"] or "(sem título)"), section=(number > 1))
        if details:
            print_message("     ", " · ".join(details), role="detail")
        print_message("     ", match["url"])
