"""CLI para remessas de áudio com download e conversão independentes."""

import argparse
import asyncio
from difflib import get_close_matches
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

from . import messages
from .processing import media
from .processing.cache import clear_cache
from .processing.migration import migrate_legacy_state
from .processing.pipeline import execute
from .processing.state import (
    default_retry_path,
    lock_state,
    manifest_from_retry,
    pending_identity,
    read_retry_queue,
    retry_entry,
    state_directory,
    write_state,
)
from .processing.update import find_update_script, run_update_with_progress
from .terminal import (
    create_progress,
    loading_indicator,
    log_message,
    print_message,
    progress_supported,
    prompt_input,
    song as song_title,
)
from .tracks.album import album_rows, save_album_csv, search_album
from .tracks.manifest import (
    DEFAULT_CONVERSIONS,
    DEFAULT_DOWNLOADS,
    manifest_from_rows,
    positive_concurrency,
    read_song_list,
    safe_name,
    song_key,
    unique_song_links,
    validate_video_link,
    video_identity,
)
from .tracks.metadata import track_names
from .tracks.mix import DEFAULT_MIX_LIMIT, mix_from_query, read_mix, search_mixes
from .tracks.removal import read_removal_list, removal_targets
from .tracks.search import clean_search_name, read_search_tracks, search_songs, search_words, selected_video, write_search_results


# Aplica e exibe os limites informados pelas flags ou pelos padrões do aplicativo.
def choose_concurrency(manifest, args):
    downloads = DEFAULT_DOWNLOADS if args.downloads is None else positive_concurrency(args.downloads, "Downloads simultâneos")
    conversions = DEFAULT_CONVERSIONS if args.conversions is None else positive_concurrency(args.conversions, "Conversões simultâneas")
    limits = {"downloads": downloads, "conversions": conversions}
    manifest["config"].update(limits)
    print_message(f"Downloads simultâneos: {downloads} | Conversões simultâneas: {conversions}", role="detail")
    return limits


# Resolve a pasta de músicas do usuário conforme o sistema operacional.
def music_directory() -> Path:
    home = Path.home()
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        from uuid import UUID

        # FOLDERID_Music: usa a localização real do Windows, inclusive pastas redirecionadas.
        folder_id = UUID("4bd8d571-6d19-48d3-be97-422220080e43")
        guid = (ctypes.c_ubyte * 16).from_buffer_copy(folder_id.bytes_le)
        result = ctypes.c_wchar_p()
        shell = ctypes.windll.shell32
        shell.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        shell.SHGetKnownFolderPath.restype = ctypes.c_long
        if shell.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(result)) == 0:
            try:
                return Path(result.value)
            finally:
                ctypes.windll.ole32.CoTaskMemFree(result)
        raise OSError("não foi possível localizar a pasta Músicas do Windows")
    if sys.platform == "darwin":
        return home / "Music"
    config = home / ".config" / "user-dirs.dirs"
    if config.is_file():
        for line in config.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r'\s*XDG_MUSIC_DIR="(.*)"\s*', line)
            if match:
                value = match.group(1).replace("$HOME", str(home))
                path = Path(value)
                if path.is_absolute() and (path == home or home in path.parents):
                    return path
    return home / "Music"


# Centraliza os logs de filas informadas por arquivo, inclusive filas de versões antigas.
def retry_logs(value):
    root = state_directory().resolve()
    path = Path(value).resolve()
    if path != root and path.is_relative_to(root):
        return path
    for parent in path.parents:
        if parent.name == "downloads":
            target = root / path.relative_to(parent)
            if target.resolve().is_relative_to(root):
                return target
            break
    identifier = hashlib.sha256(str(path).encode()).hexdigest()[:16]
    target = root / f"retomada-{identifier}"
    if not target.resolve().is_relative_to(root):
        raise ValueError(f"diretório de logs inválido: {target}")
    return target


# Retoma a primeira faixa pendente ou todos os itens de uma fila, preservando as demais.
def resume_queue(args):
    path = Path(args.file).expanduser() if args.file else default_retry_path()
    if args.file and not path.is_file():
        raise ValueError(f"arquivo de retomada não encontrado: {path}")
    queue = read_retry_queue(path)
    items = queue["items"] if args.file is not None else queue["items"][:1]
    if not items:
        print_message("Nenhuma música pendente para retomar.")
        return 0
    if not media.check_tools():
        return 1
    if not args.yes:
        if prompt_input(f"Retomar {len(items)} música(s)? [s/N] ").strip().casefold() not in {"s", "sim"}:
            print_message(messages.CANCELLED)
            return 0
    items, ignored = unique_song_links(items)
    if ignored:
        for item in ignored:
            queue["items"].remove(item)
        write_state(path, queue)
    selected = manifest_from_retry(items[0])
    limits = choose_concurrency(selected, args)
    groups = {}
    changed = False
    for item in items:
        manifest = manifest_from_retry(item)
        manifest["config"].update(limits)
        destination = args.destination.expanduser().resolve() if args.destination else Path(item["destination"])
        logs = retry_logs(item["logs"]).resolve()
        if (item["logs"], item["destination"]) != (str(logs), str(destination)):
            item.update(logs=str(logs), destination=str(destination))
            changed = True
        key = (str(destination), str(logs), manifest["format"], manifest["quality"], json.dumps(manifest["config"], sort_keys=True))
        if key in groups:
            groups[key][0]["songs"].extend(manifest["songs"])
        else:
            manifest["_retry_file"] = path
            manifest["_ask_missing_name"] = not args.yes
            groups[key] = (manifest, destination, logs)
    if changed:
        write_state(path, queue)
    success = asyncio.run(execute_batch(groups.values(), offer_repair=not args.yes))
    return 0 if success else 1


# Processa todas as remessas antes de oferecer a correção de links pendentes.
async def execute_batch(groups, *, offer_repair):
    failures = []
    groups = list(groups)
    for manifest, destination, logs in groups:
        if not await execute_with_loading(manifest, destination, True, logs):
            failures.append((manifest, destination, logs))
    if not failures or not offer_repair:
        return not failures

    queues = {}
    repairs = []
    unresolved = False
    for manifest, destination, logs in failures:
        path = manifest.get("_retry_file") or default_retry_path()
        if path not in queues:
            queues[path] = {pending_identity(item): item for item in read_retry_queue(path)["items"]}
        state = json.loads((logs / "resultado.json").read_text(encoding="utf-8"))
        pending = []
        for song in manifest["songs"]:
            identity = pending_identity(retry_entry(song, manifest, destination, logs))
            item = queues[path].get(identity)
            result = state.get(song["key"], {})
            if result.get("status") != "falhou":
                continue
            if result.get("repair_link") and item is not None:
                label = item["name"] or result.get("title") or "(sem nome)"
                if not repairs and not pending:
                    print_message("Links pendentes", role="heading", section=True)
                print_message(f"[{item['album']} / ", song_title(label), "] ", item["url"] or "(link vazio)")
                print_message("  ", result["error"], role="error")
                pending.append(item)
            else:
                unresolved = True
        if pending:
            repairs.append((manifest, destination, logs, path, pending))
    if not repairs:
        return False
    if read_repair_answer("Corrigir links pendentes agora? [s/N] ").casefold() not in {"s", "sim"}:
        return False

    groups_to_retry = []
    links = {}
    for manifest, destination, logs in groups:
        for song in manifest["songs"]:
            folder = (str(destination.resolve()), song["album"].casefold())
            links.setdefault(folder, {})[song["key"]] = video_identity(song["url"])
    for queue in queues.values():
        for item in queue.values():
            folder = (item["destination"], item["album"].casefold())
            key = song_key(item["album"], item["name"], item.get("original_url", item["url"]))
            links.setdefault(folder, {})[key] = video_identity(item["url"])
    for manifest, destination, logs, path, pending in repairs:
        songs = []
        for item in pending:
            label = item["name"] or item["url"] or "faixa sem nome"
            while True:
                url = read_repair_answer(f"[{item['album']} / ", song_title(label), "] Novo link (Enter para adiar): ")
                if not url:
                    unresolved = True
                    break
                try:
                    validate_video_link(url)
                except ValueError as exc:
                    log_message(f"Aviso: {exc}", role="warning", file=sys.stderr)
                    continue
                folder = (item["destination"], item["album"].casefold())
                key = song_key(item["album"], item["name"], item.get("original_url", item["url"]))
                new_link = video_identity(url)
                if any(other != key and link == new_link for other, link in links[folder].items()):
                    log_message("Aviso: esse vídeo já está nesta pasta da remessa.", role="warning", file=sys.stderr)
                    continue
                links[folder][key] = new_link
                item.setdefault("original_url", item["url"])
                item["url"] = url
                if url != item["original_url"]:
                    item.pop("manual_name", None)
                songs.extend(manifest_from_retry(item)["songs"])
                write_state(path, {"version": 1, "items": list(queues[path].values())})
                break
        if songs:
            groups_to_retry.append(({**manifest, "songs": songs, "_retry_file": path}, destination, logs))

    for manifest, destination, logs in groups_to_retry:
        if not await execute_with_loading(manifest, destination, True, logs):
            unresolved = True
    return not unresolved


# Lê a resposta de correção ou retorna uma string vazia ao fim da entrada.
def read_repair_answer(*parts):
    try:
        return prompt_input(*parts).strip()
    except EOFError:
        return ""


# Executa a remessa com animação de atividade no terminal interativo.
async def execute_with_loading(manifest, destination, resume, logs):
    progress = create_progress(
        (song["key"] for song in manifest["songs"]),
        downloads=manifest["config"]["downloads"], conversions=manifest["config"]["conversions"],
    )
    async with loading_indicator(progress):
        success = await execute(manifest, destination, resume, logs, stages=progress["states"])
    if success or not manifest.get("_ask_missing_name"):
        return success
    followup, other_failures = collect_manual_titles(manifest, destination, logs)
    if not followup:
        return False
    retry_manifest = {**manifest, "songs": followup, "_ask_missing_name": False}
    return await execute_with_loading(retry_manifest, destination, True, logs) and not other_failures


# Pede os títulos ausentes e registra as respostas na fila de retomada.
def collect_manual_titles(manifest, destination, logs):
    path = manifest.get("_retry_file") or default_retry_path()
    queue = read_retry_queue(path)
    pending = {(item["album"], item["name"], item["url"]): item for item in queue["items"]
               if item["destination"] == str(destination.resolve()) and item["logs"] == str(logs.resolve())}
    state = json.loads((logs / "resultado.json").read_text(encoding="utf-8"))
    followup = []
    other_failures = False
    for song in manifest["songs"]:
        result = state.get(song["key"], {})
        if result.get("status") != "falhou":
            continue
        item = pending.get((song["album"], song["name"], song["url"]))
        if not result.get("missing_name") or item is None:
            other_failures = True
            continue
        try:
            title = prompt_input(f"[{song['album']}] Sem título para {song['url']}. Nome da música (Enter para adiar): ").strip()
        except EOFError:
            title = ""
        if not track_names({}, title)[0]:
            other_failures = True
            continue
        item["manual_name"] = title
        write_state(path, queue)
        followup.append({**song, "index": item["index"], "manual_name": title})
    return followup, other_failures


class PortugueseParser(argparse.ArgumentParser):
    # Reconhece variações de hífen e maiúsculas e sugere flags próximas quando há erro.
    def _parse_optional(self, arg_string):
        normalized = arg_string.translate(str.maketrans({"–": "-", "—": "--", "−": "-"}))
        if not normalized.startswith("-") or normalized in {"-", "--"} or re.fullmatch(r"-\d+", normalized):
            return super()._parse_optional(arg_string)
        option, separator, value = normalized.partition("=")
        if option in self._option_string_actions:
            return super()._parse_optional(normalized)
        # A forma curta da força distingue maiúsculas para preservar -f como arquivo.
        aliases = {name.lstrip("-").casefold(): name for name in self._option_string_actions if name != "-F"}
        name = option.lstrip("-").casefold()
        if name in aliases:
            canonical = aliases[name]
            return super()._parse_optional(canonical + (separator + value if separator else ""))
        matches = get_close_matches(name, aliases, n=3, cutoff=0.6)
        suggestions = []
        for match in matches:
            action = self._option_string_actions[aliases[match]]
            suggestion = next((flag for flag in action.option_strings if flag.startswith("--")), aliases[match])
            if suggestion not in suggestions:
                suggestions.append(suggestion)
        detail = f"flag desconhecida: {option!r}."
        if suggestions:
            detail += "\nVocê quis dizer " + ", ".join(suggestions) + "?"
        self.error(detail)

    # Apresenta erros de argumentos em português, preservando os nomes das flags.
    def error(self, message):
        self.print_usage(sys.stderr)
        for original, translated in (("expected one argument", "esperado um argumento"),
                                     ("invalid int value", "esperado um número inteiro"),
                                     ("not allowed with argument", "não pode ser usado com"),
                                     ("one of the arguments", "uma das opções"),
                                     ("the following arguments are required", "as seguintes opções são obrigatórias"),
                                     ("is required", "é obrigatória"),
                                     ("ignored explicit argument", "valor não permitido"),
                                     ("unrecognized arguments", "argumentos desconhecidos"),
                                     ("argument ", "opção ")):
            message = message.replace(original, translated)
        print_message(f"Erro: argumentos inválidos ou conflitantes. {message}", file=sys.stderr, role="error", section=True)
        print_message(f"Consulte '{self.prog} -h'.", file=sys.stderr)
        self.exit(2)

    # Traduz o rótulo de uso produzido pelo argparse.
    def format_usage(self):
        return super().format_usage().replace("usage:", "Uso:", 1)

    # Traduz o rótulo de uso no texto completo da ajuda.
    def format_help(self):
        return super().format_help().replace("usage:", "Uso:", 1)


# Configura as opções de diagnóstico, validação e retomada da CLI.
def build_parser():
    parser = PortugueseParser(prog="musics", add_help=False, allow_abbrev=False,
                              description="Baixa e organiza remessas de áudio.",
                              epilog=("Comandos: musics add, musics find, musics find album, musics find mix, "
                                      "musics rm e musics update. Use -h após o comando para ver as opções."))
    parser._optionals.title = "Opções"
    parser.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("-dg", "--diagnose", action="store_true", help="verifica as dependências")
    actions.add_argument("-v", "--validate", type=Path, metavar="ARQUIVO", help="valida uma lista CSV ou TXT")
    actions.add_argument("-r", "--resume", nargs="?", const=True, type=Path, metavar="ARQUIVO", help="retoma uma faixa pendente ou uma remessa indicada")
    parser.add_argument("-f", "--file", nargs="?", const="", metavar="ARQUIVO", help="com -r, retoma uma lista; sem caminho, usa a fila padrão de retomada")
    parser.add_argument("-de", "--destination", type=Path, metavar="PASTA",
                        default=None, help="substitui a pasta de músicas padrão")
    parser.add_argument("-y", "--yes", action="store_true", help="confirma a execução sem perguntar")
    parser.add_argument("-dl", "--downloads", type=int, metavar="N", help="define downloads simultâneos")
    parser.add_argument("-c", "--conversions", type=int, metavar="N", help="define conversões simultâneas")
    return parser


# Configura os argumentos do subcomando add, find ou rm.
def build_add_parser(command="add"):
    descriptions = {"rm": "Remove músicas da biblioteca ou limpa os dados do aplicativo.",
                    "add": "Adiciona músicas por links do YouTube ou importa uma lista.",
                    "find": "Busca músicas no YouTube pelo nome e oferece o download."}
    parser = PortugueseParser(prog=f"music {command}", add_help=False, allow_abbrev=False,
                              description=descriptions[command])
    parser._optionals.title = "Opções"
    parser.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")
    source = parser.add_mutually_exclusive_group() if command in {"add", "rm"} else parser
    source.add_argument("-f", "--file", nargs="?", const="", metavar="ARQUIVO",
                        help=("lê nomes de um arquivo TXT ou CSV; sem arquivo, pergunta o caminho" if command == "find"
                              else "lê músicas de um arquivo CSV ou TXT; sem arquivo, pergunta o caminho"))
    parser.add_argument("-de", "--destination", type=Path, metavar="PASTA",
                        help="substitui a pasta de músicas padrão")
    confirmation = parser.add_mutually_exclusive_group() if command == "find" else parser
    confirmation.add_argument("-y", "--yes", action="store_true", help="confirma a operação sem perguntar")
    if command == "find":
        confirmation.add_argument("--review", action="store_true", help="permite conferir e escolher a versão de cada faixa")
        parser.epilog = ("Use musics find album para consultar um álbum ou musics find mix "
                         "para buscar mixes e playlists por nome ou link.")
    if command == "add":
        source.add_argument("-re", "--repeat", action="store_true",
                            help="pede links em sequência e inicia o download ao receber uma linha vazia")
    if command == "rm":
        source.add_argument("--cache", action="store_true", help="limpa logs, histórico e fila de retomada e preserva a estrutura de pastas")
        parser.add_argument("-F", "--force", action="store_true", help="com --cache, remove toda a pasta de estado sem perguntar")
    downloads_help = {"rm": "ignorado na remoção, que é sequencial",
                      "find": "define buscas e downloads simultâneos",
                      "add": "define downloads simultâneos"}
    parser.add_argument("-dl", "--downloads", type=int, metavar="N", help=downloads_help[command])
    parser.add_argument("-c", "--conversions", type=int, metavar="N", help="ignorado na remoção, que é sequencial" if command == "rm" else "define conversões simultâneas")
    return parser


# Escolhe um diretório de logs estável para cada arquivo de entrada.
def logs_for_file(path: Path):
    identifier = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:8]
    return state_directory() / f"{safe_name(path.stem.lstrip('.') or 'lista')}-{identifier}"


# Lê os links de uma remessa interativa até receber uma linha vazia ou o fim da entrada.
def read_interactive_links():
    links = []
    while True:
        try:
            url = prompt_input("Link do YouTube (Enter em branco para terminar): ").strip()
        except EOFError:
            break
        if not url:
            break
        links.append(url)
    return links


# Solicita os dados e inicia o download de uma ou várias faixas.
def add_songs(args):
    if args.file is None:
        album = prompt_input(messages.ALBUM_PROMPT).strip()
        links = read_interactive_links() if args.repeat else [prompt_input("URL da música: ").strip()]
        if not links:
            print_message("Nenhum link adicionado.")
            return 0
        rows = [(album, "", url) for url in links]
        manifest = manifest_from_rows(rows, allow_invalid_links=True)
        urls = "\0".join(song["url"] for song in manifest["songs"])
        identifier = song_key(manifest["albums"][0], "", urls)
        logs = state_directory() / f"add-{identifier}"
    else:
        path = Path(args.file or prompt_input(messages.FILE_PROMPT).strip()).expanduser()
        manifest = read_song_list(path, allow_invalid_links=True)
        logs = logs_for_file(path)
    manifest["_auto_names"] = True
    destination = args.destination.expanduser() if args.destination else music_directory()
    messages.show_batch_summary(manifest, destination)
    if not media.check_tools():
        return 1
    if args.file is not None and not args.yes and prompt_input(messages.AUTHORIZE_DOWNLOAD).strip().casefold() not in {"s", "sim"}:
        print_message(messages.CANCELLED)
        return 0
    choose_concurrency(manifest, args)
    return 0 if asyncio.run(execute_batch([(manifest, destination, logs)], offer_repair=not args.yes)) else 1


# Apresenta os vídeos encontrados e registra as escolhas e as faixas puladas.
def review_search_results(rows):
    for index, row in enumerate(rows):
        matches = row.pop("_matches", [])
        if not matches:
            continue
        messages.show_versions(row["nome"], matches)
        while True:
            answer = prompt_input("Qual versão? [Enter = 1, 0 = pular]: ").strip()
            try:
                choice = int(answer or "1")
            except ValueError:
                choice = -1
            if choice == 0:
                row["status"] = "pulada"
                break
            if 1 <= choice <= len(matches):
                rows[index] = selected_video(row, matches[choice - 1])
                break
            print_message(f"Digite um número entre 0 e {len(matches)}.", role="warning")


# Configura as opções comuns às buscas de playlists.
def build_playlist_parser(kind):
    description = ("Busca um mix ou playlist do YouTube e oferece baixar um MP3 por faixa ou salvar os links."
                   if kind == "mix" else "Busca um álbum no YouTube e oferece baixar as faixas ou salvar os links.")
    parser = PortugueseParser(
        prog=f"musics find {kind}", add_help=False, allow_abbrev=False, description=description,
    )
    parser._optionals.title = "Opções"
    parser.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")
    if kind == "mix":
        parser._positionals.title = "Consulta"
        parser.add_argument("query", nargs="?", metavar="NOME_OU_LINK",
                            help="nome ou link com list= entre aspas; se omitido, pergunta no terminal")
        parser.add_argument("--limit", type=int, metavar="N",
                            help=f"consulta as primeiras N posições (padrão: {DEFAULT_MIX_LIMIT} nos mixes automáticos e todas nas demais playlists)")
    parser.add_argument("-de", "--destination", type=Path, metavar="PASTA",
                        help="substitui a pasta de músicas padrão")
    parser.add_argument("-dl", "--downloads", type=int, metavar="N", help="define downloads simultâneos")
    parser.add_argument("-c", "--conversions", type=int, metavar="N", help="define conversões simultâneas")
    return parser


# Busca um álbum e apresenta as ações disponíveis para suas faixas.
def find_album(args):
    query = prompt_input("Nome do álbum (ou Artista - Álbum): ").strip()
    if not search_words(query):
        raise ValueError("informe o nome do álbum")
    if not shutil.which("yt-dlp"):
        raise ValueError(messages.MISSING_YT_DLP)
    log = state_directory() / "find-album" / "busca.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    print_message(f"Buscando álbum no YouTube: {query}", role="heading", section=True, flush=True)
    try:
        album = asyncio.run(search_album(query, log))
    except RuntimeError as exc:
        print_message(f"Falha na busca do álbum: {exc}", role="error", file=sys.stderr)
        return 1
    if album is None:
        print_message(f"Nenhum álbum encontrado para {query!r}.", role="warning")
        return 1

    return playlist_actions(args, album, log, "album")


def choose_mix(mixes):
    print_message("Mixes e playlists encontrados", role="heading", section=True)
    for number, mix in enumerate(mixes, 1):
        print_message(f"{number}. ", song_title(mix.title), f" — {mix.channel}" if mix.channel else "")
        print_message("   ", mix.url, role="detail")
    while True:
        try:
            answer = prompt_input("Qual lista? [Enter = 1, 0 = sair]: ").strip()
        except EOFError:
            return None
        if answer == "0":
            return None
        try:
            choice = int(answer or "1")
        except ValueError:
            choice = -1
        if 1 <= choice <= len(mixes):
            return mixes[choice - 1]
        print_message(f"Digite um número entre 0 e {len(mixes)}.", role="warning")


def find_mix(args):
    if args.limit is not None and args.limit < 1:
        raise ValueError("--limit deve ser um inteiro maior ou igual a 1")
    query = (args.query if args.query is not None else prompt_input("Nome ou link do mix ou playlist: ")).strip()
    if not search_words(query):
        raise ValueError("informe o nome ou link do mix")
    mix = mix_from_query(query)
    if not shutil.which("yt-dlp"):
        raise ValueError(messages.MISSING_YT_DLP)
    log = state_directory() / "find-mix" / "busca.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        if not mix:
            print_message(f"Buscando mixes e playlists no YouTube: {query}", role="heading", section=True, flush=True)
            mixes = asyncio.run(search_mixes(query, log))
            if not mixes:
                print_message(f"Nenhum mix ou playlist encontrado para {query!r}.", role="warning")
                return 1
            mix = choose_mix(mixes)
            if not mix:
                return 0
        limit = mix.track_limit(args.limit)
        scope = f" (até {limit} posições)" if limit is not None else ""
        print_message(f"Consultando faixas{scope}...", role="heading", section=True, flush=True)
        playlist = asyncio.run(read_mix(mix, log, limit))
    except RuntimeError as exc:
        print_message(f"Falha na consulta do mix: {exc}", role="error", file=sys.stderr)
        return 1
    return playlist_actions(args, playlist, log, "mix")


# Usa a lista exibida para baixar ou salvar sem consultar novamente o YouTube.
def playlist_actions(args, playlist, log, kind):
    title, url, tracks = playlist
    messages.show_playlist(title, url, tracks, kind)
    if not tracks:
        print_message("Nenhuma faixa disponível nesta playlist.", role="warning")
        return 1
    print_message("1. Baixar as faixas listadas\n2. Salvar links em CSV\n0. Sair", section=True)
    while True:
        try:
            choice = prompt_input("Escolha uma opção [Enter = sair]: ").strip()
        except EOFError:
            return 0
        if choice in {"", "0"}:
            return 0
        if choice in {"1", "2"}:
            break
        print_message("Escolha 1, 2 ou 0.", role="warning")

    rows = album_rows(title, tracks)
    if choice == "2":
        path = save_album_csv(Path.cwd(), rows, kind=kind)
        print_message(f"Links salvos em: {path}", role="success", section=True)
        return 0

    if not media.check_tools():
        return 1
    manifest = manifest_from_rows(rows)
    manifest["_auto_names"] = True
    destination = args.destination.expanduser() if args.destination else music_directory()
    logs = log.parent / f"{kind}-{song_key(title, '', url)}"
    messages.show_batch_summary(manifest, destination)
    choose_concurrency(manifest, args)
    return 0 if asyncio.run(execute_batch([(manifest, destination, logs)], offer_repair=True)) else 1


# Busca faixas por nome e oferece a revisão e o download.
def find_songs(args):
    output = None
    if args.file is None:
        name = prompt_input("Nome da música (ou Artista - Música): ").strip()
        if not name:
            raise ValueError("informe o nome da música")
        names = [name]
        logs = state_directory() / "find"
    else:
        filename = args.file or prompt_input("Caminho do arquivo TXT ou CSV: ").strip()
        if not filename:
            raise ValueError("informe o caminho do arquivo")
        path = Path(filename).expanduser()
        tracks = read_search_tracks(path)
        output = path.with_name(f"{path.stem}_find.csv")
        default_album = safe_name(path.stem.lstrip(".") or "Busca")
        names = [name for name, _ in tracks]
        albums = [safe_name(album) if album else default_album for _, album in tracks]
        logs = logs_for_file(output)
    if not shutil.which("yt-dlp"):
        raise ValueError(messages.MISSING_YT_DLP)
    search_limit = DEFAULT_DOWNLOADS if args.downloads is None else positive_concurrency(args.downloads, "Buscas e downloads simultâneos")
    logs.mkdir(parents=True, exist_ok=True)
    print_message(f"Buscando {len(names)} faixa(s) no YouTube, até {min(search_limit, len(names))} por vez...", role="heading", section=True, flush=True)
    rows = asyncio.run(search_songs(names, logs / "busca.log", search_limit, review=args.review))
    if args.review:
        review_search_results(rows)
    if output is not None:
        rows = [{**row, "album": album} for row, album in zip(rows, albums, strict=True)]
        write_search_results(output, rows)
        print_message(f"Resultado da busca: {output}", role="success", section=True)
    found = [row for row in rows if row["url"]]
    if not found:
        return 0 if any(row["status"] == "pulada" for row in rows) else 1
    if not args.yes:
        try:
            answer = prompt_input(f"Baixar {len(found)} faixa(s) encontrada(s)? [S/n] ").strip().casefold()
            while answer not in {"", "s", "sim", "n", "não", "nao"}:
                answer = prompt_input("Responda s ou n [S/n]: ").strip().casefold()
        except EOFError:
            return 0
        if answer in {"n", "não", "nao"}:
            return 0
    if output is None:
        album = safe_name(prompt_input(messages.ALBUM_PROMPT).strip())
        found = [{**row, "album": album} for row in found]
    if not media.check_tools():
        return 1
    manifest = manifest_from_rows([(row["album"], clean_search_name(row["nome"]), row["url"]) for row in found])
    manifest["_auto_names"] = True
    destination = args.destination.expanduser() if args.destination else music_directory()
    if output is None:
        logs = state_directory() / f"add-{manifest['songs'][0]['key']}"
    choose_concurrency(manifest, args)
    return 0 if asyncio.run(execute_batch([(manifest, destination, logs)], offer_repair=not args.yes)) else 1


# Localiza e exibe os áudios solicitados e os remove com confirmação ou com a flag -y.
def remove_songs(args):
    if args.file is None:
        rows = [(prompt_input(messages.ALBUM_PROMPT).strip(), prompt_input("Nome da música (sem extensão): ").strip(), "", None)]
    else:
        path = Path(args.file or prompt_input(messages.FILE_PROMPT).strip()).expanduser()
        rows = read_removal_list(path)
    base = (args.destination.expanduser() if args.destination else music_directory()).resolve()
    targets = removal_targets(rows, base)
    if not targets:
        print_message("Nenhum áudio encontrado para remover.")
        return 0
    print_message("Arquivos que serão removidos:", role="heading", section=True)
    for file in targets:
        print_message("  ", str(file).removesuffix(file.name), song_title(file.name))
    if not args.yes and prompt_input(f"Excluir definitivamente {len(targets)} arquivo(s)? [s/N] ").strip().casefold() not in {"s", "sim"}:
        print_message(messages.CANCELLED)
        return 0
    failures = 0
    for file in targets:
        try:
            if file.parent.is_symlink() or file.parent.resolve().parent != base or file.is_symlink() or not file.is_file():
                raise ValueError(f"arquivo alterado ou inseguro: {file}")
            file.unlink()
            print_message("Removido: ", str(file).removesuffix(file.name), song_title(file.name), role="success")
        except (OSError, ValueError) as exc:
            failures += 1
            print_message(f"Falha ao remover: {exc}", role="error", file=sys.stderr)
    print_message(f"Resultado: {len(targets) - failures} removidos, {failures} falhos.",
                  role="error" if failures else "success", section=True)
    return 1 if failures else 0


# Solicita confirmação para a limpeza simples e protege a fila enquanto apaga o estado.
def remove_cache(args):
    path = state_directory()
    if not path.exists() and not path.is_symlink():
        print_message("Nenhum arquivo de estado para limpar.")
        return 0
    with lock_state() as state:
        if not (args.yes or args.force):
            answer = prompt_input(f"Apagar os logs, o histórico e a fila de retomada em {state}? [s/N] ")
            if answer.strip().casefold() not in {"s", "sim"}:
                print_message(messages.CANCELLED)
                return 0
        clear_cache(state, force=args.force)
        print_message(f"Diretório removido: {state}" if args.force else f"Arquivos de estado limpos: {state}", role="success")
    return 0


# Analisa os argumentos antes de acessar o estado compartilhado.
def run_state_command(command, argv):
    if command == "find" and argv and argv[0] in {"album", "mix"}:
        args = build_playlist_parser(argv[0]).parse_args(argv[1:])
        operation = find_mix if argv[0] == "mix" else find_album
    else:
        parser = build_add_parser(command)
        args = parser.parse_args(argv)
        operation = {"add": add_songs, "find": find_songs, "rm": remove_songs}[command]
        if command == "rm":
            if args.force and not args.cache:
                parser.error("use -F somente com --cache")
            if args.cache:
                if any(value is not None for value in (args.destination, args.downloads, args.conversions)):
                    parser.error("--cache não aceita destino nem flags de concorrência")
                return remove_cache(args)
    with lock_state() as state:
        migrate_legacy_state(state)
        return operation(args)


# Atualiza a instalação usando o script do clone localizado.
def update_app(argv):
    parser = PortugueseParser(
        prog="musics update",
        add_help=False,
        allow_abbrev=False,
        description="Atualiza a instalação a partir do clone local do MusicDownloads.",
    )
    parser._optionals.title = "Opções"
    parser.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")
    parser.add_argument("--details", action="store_true", help="mostra a saída completa do Git e do pipx")
    args = parser.parse_args(argv)

    command = ["bash", str(find_update_script())]
    if args.details:
        command.append("--details")
    if args.details or not progress_supported():
        code = subprocess.run(command, check=False).returncode
        if code:
            print_message(f"Falha na atualização (código {code}).", role="error", section=True, file=sys.stderr)
    else:
        code = asyncio.run(run_update_with_progress(command))
    return code if code >= 0 else 128 - code


# Interpreta os argumentos e encaminha a operação solicitada pelo usuário.
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in {"add", "rm", "find", "update"}:
        try:
            if argv[0] == "update":
                return update_app(argv[1:])
            return run_state_command(argv[0], argv[1:])
        except (OSError, ValueError, EOFError) as exc:
            messages.show_error(exc)
            return 2
        except KeyboardInterrupt:
            print_message("Interrompido; execute novamente para continuar.", role="warning", file=sys.stderr)
            return 130
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.file is not None and (args.resume is None or args.resume is not True):
        parser.error("use -r -f [ARQUIVO]")
    try:
        if args.diagnose:
            return 0 if media.check_tools() else 1
        if args.resume is True and (not args.file or Path(args.file).suffix.casefold() == ".json"):
            with lock_state() as state:
                if not args.file:
                    migrate_legacy_state(state)
                return resume_queue(args)
        manifest_path = Path(args.file).expanduser() if args.file else (args.validate or args.resume).expanduser()
        manifest = read_song_list(manifest_path, allow_invalid_links=not args.validate)
        destination = args.destination.expanduser() if args.destination else music_directory()
        logs = logs_for_file(manifest_path)
        messages.show_batch_summary(manifest, destination)
        if args.validate:
            return 0
        if not media.check_tools():
            return 1
        if not args.yes and prompt_input(messages.AUTHORIZE_DOWNLOAD).strip().casefold() not in {"s", "sim"}:
            print_message(messages.CANCELLED)
            return 0
        if args.resume:
            manifest["_auto_names"] = True
            manifest["_ask_missing_name"] = not args.yes
        choose_concurrency(manifest, args)
        with lock_state() as state:
            migrate_legacy_state(state)
            return 0 if asyncio.run(execute_batch([(manifest, destination, logs)], offer_repair=not args.yes)) else 1
    except (OSError, ValueError, EOFError) as exc:
        messages.show_error(exc)
        return 2
    except KeyboardInterrupt:
        print_message("Interrompido; use 'musics -r -f' para continuar.", role="warning", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
