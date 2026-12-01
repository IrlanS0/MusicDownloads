"""CLI para remessas de áudio com download e conversão independentes."""

import argparse
import asyncio
import csv
from datetime import datetime, timezone
from difflib import get_close_matches
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

import yaml

from . import media
from .manifest import (
    DEFAULT_CONVERSIONS,
    DEFAULT_DOWNLOADS,
    manifest_from_rows,
    positive_concurrency,
    read_manifest,
    read_song_list,
    safe_name,
    song_key,
    unique_song_links,
    validate_video_link,
    video_identity,
)
from .metadata import clean_title, indexed_name, track_names
from .search import clean_search_query, ranked_videos, read_search_tracks, search_words
from .state import (
    assign_indexes,
    completed_song,
    manifest_from_retry,
    pending_identity,
    prune_sessions,
    read_retry_queue,
    retry_entry,
    write_state,
)
from .terminal import create_progress, loading_indicator, log_message, print_message, prompt_input


SEARCH_LIMIT = 15


# Lê a escolha do usuário, usando o valor sugerido ao pressionar Enter.
def ask_concurrency(label, value, default, yes):
    if value is not None:
        return positive_concurrency(value, label)
    if not yes and sys.stdin.isatty():
        while True:
            entered = prompt_input(f"{label} [Enter = {default}]: ").strip()
            try:
                return positive_concurrency(int(entered) if entered else default, label)
            except ValueError:
                print_message(f"Aviso: {label.lower()} deve ser um inteiro maior ou igual a 1.", file=sys.stderr)
    return default


# Solicita a concorrência no terminal ou aplica flags e valores padrão sem interação.
def choose_concurrency(manifest, args):
    for field, label in (("downloads", "Downloads simultâneos"), ("conversions", "Conversões simultâneas")):
        manifest["config"][field] = ask_concurrency(
            label, getattr(args, field, None), manifest["config"][field], args.yes
        )
    print_message(f"Downloads simultâneos: {manifest['config']['downloads']} | Conversões simultâneas: {manifest['config']['conversions']}")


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


# Registra a etapa atual para refletir o uso real das filas na barra de progresso.
def song_stage(manifest, song, stage):
    if "_progress" in manifest:
        manifest["_progress"]["states"][song["key"]] = stage


# Baixa e converte uma faixa, respeitando limites e novas tentativas.
async def run_song(song, manifest, destination, download_limit, convert_limit, logs=None):
    try:
        validate_video_link(song["url"])
    except ValueError as exc:
        return {"status": "falhou", "error": str(exc), "repair_link": True}
    key = song["key"]
    album_destination = destination / song["album"]
    album_destination.mkdir(parents=True, exist_ok=True)
    logs = logs or destination
    log_dir = logs / key
    log_dir.mkdir(parents=True, exist_ok=True)
    log = log_dir / "execucao.log"
    started = time.monotonic()
    name = song["name"]
    title = name
    status_name = name or song["url"]
    tags = []
    with tempfile.TemporaryDirectory(prefix=f"musics-{key}-") as temporary:
        temp = Path(temporary)
        if "index" in song:
            info = {}
            timed_out = False
            if not song.get("manual_name"):
                log_message(f"[{status_name}] consultando informações no YouTube")
                async with download_limit:
                    song_stage(manifest, song, "download")
                    try:
                        command = ["yt-dlp", "--ignore-config", "--no-playlist", "--skip-download", "--write-info-json", "-o", str(temp / "metadata.%(ext)s")]
                        if manifest["format"] == "mp3":
                            command.append("--write-thumbnail")
                        await media.process([*command, song["url"]], log)
                    except (OSError, RuntimeError) as exc:
                        timed_out = isinstance(exc, media.DownloadTimeout)
                        log_message(f"[{status_name}] consulta incompleta: {exc}", file=sys.stderr)
                    try:
                        info = json.loads((temp / "metadata.info.json").read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        pass
                song_stage(manifest, song, "fila")
            if timed_out and not info:
                return {"status": "falhou", "error": "tempo limite da consulta ao YouTube", "repair_link": True}
            title, artist = track_names(info if isinstance(info, dict) else {}, song.get("manual_name") or name)
            if not title:
                error = "título não encontrado; faixa guardada para retomada"
                log_message(f"[{status_name}] {error}", file=sys.stderr)
                return {"status": "falhou", "error": error, "missing_name": True}
            name = indexed_name(song["index"], title, artist)
            tags = ["-metadata", f"title={title}", "-metadata", f"artist={artist}",
                    "-metadata", f"album={song['album']}", "-metadata", f"track={song['index']}"]
        for attempt in range(1, manifest["config"]["attempts"] + 1):
            downloading = True
            try:
                log_message(f"[{name}] download (tentativa {attempt})")
                async with download_limit:
                    song_stage(manifest, song, "download")
                    await media.process(["yt-dlp", "--ignore-config", "--no-playlist", "--no-overwrites", "--concurrent-fragments", "1", "-f", "bestaudio/best", "-o", str(temp / "audio.%(ext)s"), song["url"]], log)
                song_stage(manifest, song, "fila")
                candidates = [p for p in temp.glob("audio.*") if p.is_file() and not p.name.endswith((".part", ".ytdl")) and p.stat().st_size > 0]
                if len(candidates) != 1:
                    raise RuntimeError("download não produziu exatamente um arquivo de áudio")
                source = candidates[0]
                downloading = False
                async with convert_limit:
                    song_stage(manifest, song, "conversao")
                    log_message(f"[{name}] conversão")
                    fmt = manifest["format"]
                    extension = source.suffix if fmt == "original" else "." + fmt
                    target = album_destination / (name + extension)
                    if target.exists():
                        raise RuntimeError(f"destino já existe: {target}; não foi sobrescrito")
                    staging = temp / ("convertido" + extension)
                    if fmt == "original":
                        os.replace(source, staging)
                    else:
                        codec = {"mp3": "libmp3lame", "m4a": "aac", "opus": "libopus"}[fmt]
                        id3 = ["-id3v2_version", "3"] if tags and fmt == "mp3" else []
                        await media.process(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-threads", "1", "-filter_threads", "1", "-i", str(source), "-vn", "-map", "0:a:0", "-c:a", codec, "-threads", "1", "-b:a", f"{manifest['quality']}k", *tags, *id3, str(staging)], log)
                        if not staging.is_file() or not staging.stat().st_size:
                            raise RuntimeError("conversão não produziu arquivo válido")
                        if tags and fmt == "mp3":
                            staging = await media.attach_cover(staging, temp, log)
                    # Copia primeiro para o mesmo volume do destino; o rename final é atômico.
                    with tempfile.TemporaryDirectory(prefix=".musics-", dir=album_destination) as publish_dir:
                        local_staging = Path(publish_dir) / target.name
                        shutil.copyfile(staging, local_staging)
                        if target.exists() or target.is_symlink():
                            raise RuntimeError(f"destino já existe: {target}; não foi sobrescrito")
                        os.replace(local_staging, target)
                log_message(f"[{name}] concluído: {target}")
                return {"status": "concluido", "album": song["album"], "file": target.name, "seconds": round(time.monotonic() - started, 1)}
            except asyncio.CancelledError:
                raise
            except (OSError, RuntimeError) as exc:
                song_stage(manifest, song, "fila")
                error = str(exc)
                log_message(f"[{name}] falha: {error}", file=sys.stderr)
                if not isinstance(exc, media.DownloadTimeout) and attempt < manifest["config"]["attempts"] and not (album_destination / (name + ("." + manifest["format"] if manifest["format"] != "original" else ""))).exists():
                    await asyncio.sleep(manifest["config"]["delay"] * attempt)
                    continue
                return {"status": "falhou", "error": error, "attempts": attempt,
                        "repair_link": downloading, "title": title}


# Coordena as tarefas concorrentes, a retomada e a persistência dos resultados.
async def execute(manifest, destination, resume, logs=None):
    destination.mkdir(parents=True, exist_ok=True)
    logs = logs or destination
    logs.mkdir(parents=True, exist_ok=True)
    state_path = logs / "resultado.json"
    sessions = logs / "sessoes"
    sessions.mkdir(exist_ok=True)
    session = sessions / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + f"-{os.getpid()}")
    session.mkdir()
    state = json.loads(state_path.read_text(encoding="utf-8")) if resume and state_path.exists() else {}
    if not isinstance(state, dict):
        raise ValueError("resultado.json inválido")
    retry_path = manifest.get("_retry_file", Path.cwd() / "downloads" / "retomada.json")
    queue = read_retry_queue(retry_path)
    songs, ignored = unique_song_links(manifest["songs"])
    if manifest.get("_auto_names"):
        # Faixas já concluídas não consomem um novo índice.
        active = [song for song in songs if not (resume and completed_song(song, state.get(song["key"]), destination))]
        # Se um arquivo desapareceu, proteja seu índice antes de numerar novas faixas.
        with_previous_index = [song for song in active if isinstance(state.get(song["key"]), dict)
                               and state[song["key"]].get("index")]
        new_songs = [song for song in active if song not in with_previous_index]
        indexed = {song["key"]: song for song in assign_indexes(with_previous_index + new_songs, queue, destination, logs, state)}
        songs = [indexed.get(song["key"], song) for song in songs]
    manifest = {**manifest, "songs": songs}
    if "_progress" in manifest:
        manifest["_progress"]["states"] = {song["key"]: "fila" for song in songs}
    ignored_entries = [retry_entry(song, manifest, destination, logs) for song in ignored]
    queue["items"] = [item for item in queue["items"] if item not in ignored_entries]
    entries = [retry_entry(song, manifest, destination, logs) for song in manifest["songs"]]
    for entry in entries:
        queue["items"] = [item for item in queue["items"] if pending_identity(item) != pending_identity(entry)]
        queue["items"].append(entry)
    retry_path.parent.mkdir(parents=True, exist_ok=True)
    write_state(retry_path, queue)
    dl_limit = asyncio.Semaphore(manifest["config"]["downloads"])
    cv_limit = asyncio.Semaphore(manifest["config"]["conversions"])
    tasks = []
    for song in manifest["songs"]:
        previous = state.get(song["key"])
        if resume and completed_song(song, previous, destination):
            log_message(f"[{song['name'] or previous['file']}] já concluído")
            song_stage(manifest, song, "concluido")
            queue["items"].remove(retry_entry(song, manifest, destination, logs))
            write_state(retry_path, queue)
            continue
        tasks.append(asyncio.create_task(named_task(song, manifest, destination, dl_limit, cv_limit, session)))
    try:
        for future in asyncio.as_completed(tasks):
            song, result = await future
            if "index" in song:
                result["index"] = song["index"]
            if result["status"] == "concluido":
                result.update(source_url=song["url"], source_name=song["name"], destination=str(destination.resolve()))
            state[song["key"]] = result
            song_stage(manifest, song, result["status"])
            write_state(state_path, state)
            if result["status"] == "concluido":
                queue["items"].remove(retry_entry(song, manifest, destination, logs))
            write_state(retry_path, queue)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        prune_sessions(sessions)
    current = [state.get(song["key"]) for song in manifest["songs"]]
    counts = {status: sum(isinstance(row, dict) and row.get("status") == status for row in current) for status in ("concluido", "falhou")}
    log_message(f"Resultado: {counts['concluido']} concluídos, {counts['falhou']} falhos. Relatório: {state_path}")
    if queue["items"]:
        log_message(f"Retomada: {retry_path} — use 'musics -r' ou 'musics -r -f'.")
    return not counts["falhou"]


# Retoma a primeira faixa pendente ou todos os itens de uma fila, preservando as demais.
def resume_queue(args):
    path = Path(args.file).expanduser() if args.file else Path.cwd() / "downloads" / "retomada.json"
    if not path.is_file():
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
            print_message("Cancelado.")
            return 0
    items, ignored = unique_song_links(items)
    if ignored:
        for item in ignored:
            queue["items"].remove(item)
        write_state(path, queue)
    selected = manifest_from_retry(items[0])
    choose_concurrency(selected, args)
    for item in items:
        item["config"].update({field: selected["config"][field] for field in ("downloads", "conversions")})
    write_state(path, queue)
    groups = {}
    for item in items:
        manifest = manifest_from_retry(item)
        destination = args.destination.expanduser() if args.destination else Path(item["destination"])
        logs = Path(item["logs"])
        key = (str(destination), str(logs), manifest["format"], manifest["quality"], json.dumps(manifest["config"], sort_keys=True))
        if key in groups:
            groups[key][0]["songs"].extend(manifest["songs"])
        else:
            manifest["_retry_file"] = path
            manifest["_ask_missing_name"] = not args.yes
            groups[key] = (manifest, destination, logs)
    if args.destination:
        # A alteração de destino também atualiza os itens originais da fila.
        for item in items:
            item["destination"] = str(args.destination.expanduser().resolve())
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
        path = manifest.get("_retry_file", Path.cwd() / "downloads" / "retomada.json")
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
                print_message(f"[{item['album']} / {label}] {item['url'] or '(link vazio)'}")
                print_message(f"  {result['error']}")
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
                url = read_repair_answer(f"[{item['album']} / {label}] Novo link (Enter para adiar): ")
                if not url:
                    unresolved = True
                    break
                try:
                    validate_video_link(url)
                except ValueError as exc:
                    log_message(f"Aviso: {exc}", file=sys.stderr)
                    continue
                folder = (item["destination"], item["album"].casefold())
                key = song_key(item["album"], item["name"], item.get("original_url", item["url"]))
                new_link = video_identity(url)
                if any(other != key and link == new_link for other, link in links[folder].items()):
                    log_message("Aviso: esse vídeo já está nesta pasta da remessa.", file=sys.stderr)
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


# Conserva a pendência quando a entrada do terminal é encerrada.
def read_repair_answer(prompt):
    try:
        return prompt_input(prompt).strip()
    except EOFError:
        return ""


# Associa o resultado assíncrono à faixa que o produziu.
async def named_task(song, manifest, destination, dl_limit, cv_limit, logs):
    return song, await run_song(song, manifest, destination, dl_limit, cv_limit, logs)


# Executa a remessa com animação de atividade no terminal interativo.
async def execute_with_loading(manifest, destination, resume, logs):
    progress = create_progress(manifest)
    async with loading_indicator(progress):
        success = await execute({**manifest, "_progress": progress}, destination, resume, logs)
    if success or not manifest.get("_ask_missing_name"):
        return success
    followup, other_failures = collect_manual_titles(manifest, destination, logs)
    if not followup:
        return False
    retry_manifest = {**manifest, "songs": followup, "_ask_missing_name": False}
    return await execute_with_loading(retry_manifest, destination, True, logs) and not other_failures


# Solicita os títulos após a consulta da retomada, com o cursor já restaurado.
def collect_manual_titles(manifest, destination, logs):
    path = manifest.get("_retry_file", Path.cwd() / "downloads" / "retomada.json")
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
        if not normalized.startswith("-") or normalized in {"-", "--"}:
            return super()._parse_optional(arg_string)
        option, separator, value = normalized.partition("=")
        aliases = {name.lstrip("-").casefold(): name for name in self._option_string_actions}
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
        self.exit(2, f"Erro: argumentos inválidos ou conflitantes. {message}\nConsulte '{self.prog} -h'.\n")

    # Traduz o rótulo de uso produzido pelo argparse.
    def format_usage(self):
        return super().format_usage().replace("usage:", "Uso:", 1)

    # Traduz o cabeçalho da ajuda sem alterar os comandos.
    def format_help(self):
        return super().format_help().replace("usage:", "Uso:", 1)


# Define as flags em inglês e suas descrições em português.
def build_parser():
    parser = PortugueseParser(prog="musics", add_help=False, allow_abbrev=False,
                              description="Baixa e organiza remessas de áudio.",
                              epilog="Comandos: musics add, musics find e musics rm. Use -h após o comando para ver as opções.")
    parser._optionals.title = "Opções"
    parser.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("-dg", "--diagnose", action="store_true", help="verifica as dependências")
    actions.add_argument("-v", "--validate", type=Path, metavar="ARQUIVO", help="valida uma remessa YAML")
    actions.add_argument("-r", "--resume", nargs="?", const=True, type=Path, metavar="ARQUIVO", help="retoma uma faixa pendente ou uma remessa indicada")
    parser.add_argument("-f", "--file", nargs="?", const="", metavar="ARQUIVO", help="com -r, retoma uma lista; sem caminho, usa downloads/retomada.json")
    parser.add_argument("-de", "--destination", type=Path, metavar="PASTA",
                        default=None, help="substitui a pasta de músicas padrão")
    parser.add_argument("-y", "--yes", action="store_true", help="confirma a execução sem perguntar")
    parser.add_argument("-dl", "--downloads", type=int, metavar="N", help="define downloads simultâneos")
    parser.add_argument("-c", "--conversions", type=int, metavar="N", help="define conversões simultâneas")
    return parser


# Define as opções para cadastrar uma faixa ou importar uma lista de faixas.
def build_add_parser(command="add"):
    descriptions = {"rm": "Remove músicas da biblioteca.",
                    "add": "Adiciona uma música ou importa uma lista de músicas.",
                    "find": "Busca músicas no YouTube pelo nome e oferece o download."}
    parser = PortugueseParser(prog=f"music {command}", add_help=False, allow_abbrev=False,
                              description=descriptions[command])
    parser._optionals.title = "Opções"
    parser.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")
    parser.add_argument("-f", "--file", nargs="?", const="", metavar="ARQUIVO",
                        help=("lê nomes de um arquivo TXT ou CSV; sem arquivo, pergunta o caminho" if command == "find"
                              else "lê músicas de um arquivo CSV, TXT ou YAML; sem arquivo, pergunta o caminho"))
    parser.add_argument("-de", "--destination", type=Path, metavar="PASTA",
                        help="substitui a pasta de músicas padrão")
    confirmation = parser.add_mutually_exclusive_group() if command == "find" else parser
    confirmation.add_argument("-y", "--yes", action="store_true", help="confirma a operação sem perguntar")
    if command == "find":
        confirmation.add_argument("--review", action="store_true", help="permite conferir e escolher a versão de cada faixa")
    downloads_help = {"rm": "ignorado na remoção, que é sequencial",
                      "find": "define buscas e downloads simultâneos",
                      "add": "define downloads simultâneos"}
    parser.add_argument("-dl", "--downloads", type=int, metavar="N", help=downloads_help[command])
    parser.add_argument("-c", "--conversions", type=int, metavar="N", help="ignorado na remoção, que é sequencial" if command == "rm" else "define conversões simultâneas")
    return parser


# Escolhe um diretório de logs estável para cada arquivo de entrada.
def logs_for_file(path: Path):
    identifier = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:8]
    return Path.cwd() / "downloads" / f"{safe_name(path.stem.lstrip('.') or 'lista')}-{identifier}"


# Solicita os dados e inicia o download de uma ou várias faixas.
def add_songs(argv):
    args = build_add_parser().parse_args(argv)
    if args.file is None:
        album = prompt_input("Nome do álbum: ").strip()
        url = prompt_input("URL da música: ").strip()
        manifest = manifest_from_rows([(album, "", url)], allow_invalid_links=True)
        logs = Path.cwd() / "downloads" / f"add-{manifest['songs'][0]['key']}"
    else:
        path = Path(args.file or prompt_input("Caminho do arquivo CSV, TXT ou YAML: ").strip()).expanduser()
        manifest = read_input_file(path)
        logs = logs_for_file(path)
    manifest["_auto_names"] = True
    destination = args.destination.expanduser() if args.destination else music_directory()
    print_message(f"Remessa: {len(manifest['albums'])} álbum(ns), {len(manifest['songs'])} música(s) | destino: {destination}")
    if not media.check_tools():
        return 1
    if args.file is not None and not args.yes and prompt_input("Você tem autorização para baixar esses itens e deseja continuar? [s/N] ").strip().casefold() not in {"s", "sim"}:
        print_message("Cancelado.")
        return 0
    choose_concurrency(manifest, args)
    return 0 if asyncio.run(execute_batch([(manifest, destination, logs)], offer_repair=not args.yes)) else 1


# Carrega uma lista para execução mantendo links inválidos para correção posterior.
def read_input_file(path):
    if path.suffix.casefold() in {".csv", ".txt"}:
        return read_song_list(path, allow_invalid_links=True)
    return read_manifest(path, allow_invalid_links=True)


# Consulta títulos em paralelo, preservando a ordem da lista no resultado.
async def search_songs(names, log, concurrency, *, review=False):
    limit = asyncio.Semaphore(concurrency)

    async def search_one(name):
        row = {"nome": name, "url": "", "titulo_encontrado": "", "visualizacoes": "",
               "status": "não encontrada"}
        query = clean_search_query(name)
        if not search_words(query):
            log_message(f"[{name}] informe o título da música")
            return row
        async with limit:
            try:
                with tempfile.TemporaryFile() as output:
                    await media.process(["yt-dlp", "--ignore-config", "--flat-playlist", "--dump-single-json",
                                   f"ytsearch{SEARCH_LIMIT}:{query}"], log, stdout=output)
                    output.seek(0)
                    payload = json.load(output)
                if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
                    raise ValueError("formato inesperado na resposta do yt-dlp")
                matches = ranked_videos(name, payload["entries"])
            except (OSError, ValueError, RuntimeError) as exc:
                log_message(f"[{name}] falha na busca: {exc}", file=sys.stderr)
                return {**row, "status": "erro na busca"}
        if matches and review:
            return {**row, "_matches": matches}
        if matches:
            match = matches[0]
            log_message(f"[{name}] {match['titulo_encontrado']} — {match['url']}")
            return selected_video(row, match)
        log_message(f"[{name}] nenhuma correspondência encontrada")
        return row

    return await asyncio.gather(*(search_one(name) for name in names))


# Mantém apenas os campos exportáveis da opção escolhida.
def selected_video(row, match):
    fields = {field: match[field] for field in ("url", "titulo_encontrado", "visualizacoes")}
    return {**row, **fields, "status": "encontrada"}


# Permite ouvir a versão pelo link e escolher antes de gravar o CSV ou baixar.
def review_search_results(rows):
    for index, row in enumerate(rows):
        matches = row.pop("_matches", [])
        if not matches:
            continue
        print_message(f"\nVersões de {row['nome']!r}")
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
            print_message(f"  {number}. {match['titulo_encontrado'] or '(sem título)'}")
            if details:
                print_message(f"     {' · '.join(details)}")
            print_message(f"     {match['url']}")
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
            print_message(f"Digite um número entre 0 e {len(matches)}.")


# Salva todas as buscas em um CSV que também pode ser passado ao comando add.
def write_search_results(path, rows):
    output = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False)
    temporary = Path(output.name)
    try:
        with output:
            writer = csv.DictWriter(output, fieldnames=["album", "nome", "url", "consulta", "titulo_encontrado", "visualizacoes", "status"])
            writer.writeheader()
            writer.writerows({**row, "consulta": row["nome"], "nome": clean_search_name(row["nome"])} for row in rows)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# Busca um nome ou uma lista, salva o resultado e oferece baixar os vídeos encontrados.
def find_songs(argv):
    args = build_add_parser("find").parse_args(argv)
    output = None
    if args.file is None:
        name = prompt_input("Nome da música (ou Artista - Música): ").strip()
        if not name:
            raise ValueError("informe o nome da música")
        names = [name]
        logs = Path.cwd() / "downloads" / "find"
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
        raise ValueError("yt-dlp não encontrado. Consulte 'musics -dg'.")
    search_limit = ask_concurrency(
        "Buscas e downloads simultâneos", args.downloads, DEFAULT_DOWNLOADS, args.yes or len(names) == 1
    )
    if len(names) > 1:
        args.downloads = search_limit
    logs.mkdir(parents=True, exist_ok=True)
    print_message(f"Buscando {len(names)} faixa(s) no YouTube, até {min(search_limit, len(names))} por vez...", flush=True)
    rows = asyncio.run(search_songs(names, logs / "busca.log", search_limit, review=args.review))
    if args.review:
        review_search_results(rows)
    if output is not None:
        rows = [{**row, "album": album} for row, album in zip(rows, albums, strict=True)]
        write_search_results(output, rows)
        print_message(f"Resultado da busca: {output}")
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
        album = safe_name(prompt_input("Nome do álbum: ").strip())
        found = [{**row, "album": album} for row in found]
    if not media.check_tools():
        return 1
    manifest = manifest_from_rows([(row["album"], clean_search_name(row["nome"]), row["url"]) for row in found])
    manifest["_auto_names"] = True
    destination = args.destination.expanduser() if args.destination else music_directory()
    if output is None:
        logs = Path.cwd() / "downloads" / f"add-{manifest['songs'][0]['key']}"
    choose_concurrency(manifest, args)
    return 0 if asyncio.run(execute_batch([(manifest, destination, logs)], offer_repair=not args.yes)) else 1


# Preserva títulos pesquisados que contenham separadores de caminho.
def clean_search_name(name):
    return safe_name(name.replace("/", "_").replace("\\", "_").strip().lstrip(".").strip() or "Faixa")


# Lê a identidade da faixa e, quando existir, o título encontrado na busca.
def read_removal_list(path):
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as source:
        if path.suffix.casefold() == ".csv":
            reader = csv.DictReader(source)
            fields = {field.strip().casefold(): field for field in reader.fieldnames or []}
            if "album" not in fields or not {"nome", "url"} & fields.keys():
                raise ValueError("CSV de remoção deve conter album e pelo menos uma coluna nome ou url")
            for row in reader:
                url = (row.get(fields.get("url")) or "").strip()
                if row.get(fields.get("status")) == "pulada" and not url:
                    continue
                rows.append((row[fields["album"]], row.get(fields.get("nome")), url,
                             row.get(fields.get("titulo_encontrado"))))
        elif path.suffix.casefold() == ".txt":
            for number, line in enumerate(source, 1):
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                fields = line.strip().split("|")
                if len(fields) not in {2, 3}:
                    raise ValueError(f"TXT, linha {number}: esperado álbum | nome [| URL]")
                album, name = (field.strip() for field in fields[:2])
                url = fields[2].strip() if len(fields) == 3 else ""
                if not url and name.startswith("https://"):
                    name, url = "", name
                rows.append((album, name, url, None))
        elif path.suffix.casefold() in {".yaml", ".yml"}:
            data = yaml.safe_load(source)
            if not isinstance(data, dict) or not isinstance(data.get("albuns"), list):
                raise ValueError("YAML de remoção deve conter albuns com nome e musicas")
            for album in data["albuns"]:
                if not isinstance(album, dict) or not isinstance(album.get("musicas"), list):
                    raise ValueError("álbum inválido no YAML de remoção")
                for song in album["musicas"]:
                    if not isinstance(song, dict):
                        raise ValueError("música inválida no YAML de remoção")
                    rows.append((album.get("nome"), song.get("nome"), song.get("url") or "", None))
        else:
            raise ValueError("use um arquivo CSV, TXT ou YAML para remover músicas")
    if not rows:
        raise ValueError("a lista de remoção está vazia")
    return rows


# Carrega registros de download bem-sucedido, incluindo relatórios anteriores à correção.
def removal_history(base):
    history = {}
    for path in (Path.cwd() / "downloads").glob("*/resultado.json"):
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(report, dict):
            continue
        for key, row in report.items():
            if not isinstance(row, dict) or row.get("status") != "concluido":
                continue
            album, file = row.get("album"), row.get("file")
            if not isinstance(album, str) or not isinstance(file, str):
                continue
            if row.get("destination", str(base)) == str(base):
                history.setdefault(album, []).append((key, row))
    return history


# Compara nomes de arquivo antigos e novos sem descartar qualificadores como "(Ao vivo)".
def removal_names(stem):
    unnumbered = re.sub(r"^[0-9]+ - ", "", stem)
    title, separator, artist = unnumbered.rpartition(" - ")
    variants = [stem, unnumbered]
    if separator:
        variants.extend((title, f"{artist} - {title}"))
    return {search_words(clean_title(value)) for value in variants} - {""}


# Usa o histórico da faixa sempre que possível e só aceita uma correspondência por nome normalizado.
def removal_matches(files, history, album, name, url, found_title):
    filenames = {file.name: file for file in files}
    keys = {song_key(album, title, url) for title in {name, ""}} if url else set()
    video = video_identity(url) if url else None
    recorded = set()
    for key, row in history:
        if row["file"] not in filenames:
            continue
        source_url = row.get("source_url")
        same_link = video and video[0] == "video" and isinstance(source_url, str) and video_identity(source_url) == video
        same_name = not url and name and row.get("source_name") == name
        if key in keys or same_link or same_name:
            recorded.add(filenames[row["file"]])
    if recorded:
        if len({file.stem.casefold() for file in recorded}) > 1:
            raise ValueError("o histórico aponta para mais de uma faixa; informe o nome completo do arquivo")
        return recorded

    exact = [file for file in files if name and file.stem.casefold() == name.casefold()]
    if exact:
        return exact
    for value in (found_title, name):
        normalized = search_words(clean_title(value))
        if not normalized:
            continue
        candidates = [file for file in files if normalized in removal_names(file.stem)]
        if len({file.stem.casefold() for file in candidates}) > 1:
            raise ValueError("mais de uma faixa corresponde ao nome; informe o link original ou o nome completo do arquivo")
        if candidates:
            return candidates
    return []


# Localiza apenas áudios solicitados, mostra o plano e remove após confirmação.
def remove_songs(argv):
    args = build_add_parser("rm").parse_args(argv)
    if args.file is None:
        rows = [(prompt_input("Nome do álbum: ").strip(), prompt_input("Nome da música (sem extensão): ").strip(), "", None)]
    else:
        path = Path(args.file or prompt_input("Caminho do arquivo CSV, TXT ou YAML: ").strip()).expanduser()
        rows = read_removal_list(path)
    base = (args.destination.expanduser() if args.destination else music_directory()).resolve()
    targets, seen = [], set()
    extensions = {".mp3", ".m4a", ".opus", ".webm", ".ogg", ".mp4", ".aac", ".flac", ".wav", ".mka"}
    history = removal_history(base)
    albums = {}
    for album, name, url, found_title in rows:
        album = safe_name(album)
        if (name is not None and not isinstance(name, str)) or not isinstance(url, str):
            raise ValueError("nome ou URL inválidos na lista de remoção")
        name = (name or "").strip()
        url = url.strip()
        if Path(name).suffix.casefold() in extensions:
            name = name[:-len(Path(name).suffix)]
        if not (name or url or found_title):
            raise ValueError(f"álbum {album}: informe o nome ou o link para remover a música")
        if album not in albums:
            folder = base / album
            if folder.is_symlink() or folder.resolve().parent != base:
                raise ValueError(f"pasta de álbum insegura: {folder}")
            albums[album] = [file for file in folder.iterdir() if file.suffix.casefold() in extensions
                             and file.is_file() and not file.is_symlink()] if folder.is_dir() else []
        label = name or url or found_title
        try:
            matches = removal_matches(albums[album], history.get(album, ()), album, name, url, found_title)
        except ValueError as exc:
            print_message(f"Aviso: {album}/{label}: {exc}", file=sys.stderr)
            continue
        if not matches:
            print_message(f"Aviso: música não encontrada: {album}/{label}", file=sys.stderr)
        for file in sorted(matches):
            if file not in seen:
                targets.append(file)
                seen.add(file)
    if not targets:
        print_message("Nenhum áudio encontrado para remover.")
        return 0
    print_message("Arquivos que serão removidos:")
    for file in targets:
        print_message(f"  {file}")
    if not args.yes and prompt_input(f"Excluir definitivamente {len(targets)} arquivo(s)? [s/N] ").strip().casefold() not in {"s", "sim"}:
        print_message("Cancelado.")
        return 0
    failures = 0
    for file in targets:
        try:
            if file.parent.is_symlink() or file.parent.resolve().parent != base or file.is_symlink() or not file.is_file():
                raise ValueError(f"arquivo alterado ou inseguro: {file}")
            file.unlink()
            print_message(f"Removido: {file}")
        except (OSError, ValueError) as exc:
            failures += 1
            print_message(f"Falha ao remover: {exc}", file=sys.stderr)
    print_message(f"Resultado: {len(targets) - failures} removidos, {failures} falhos.")
    return 1 if failures else 0


# Interpreta os argumentos e encaminha a operação solicitada pelo usuário.
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    commands = {"add": add_songs, "rm": remove_songs, "find": find_songs}
    if argv and argv[0] in commands:
        try:
            return commands[argv[0]](argv[1:])
        except (OSError, ValueError, yaml.YAMLError, json.JSONDecodeError, EOFError) as exc:
            print_message(f"Erro: {exc}", file=sys.stderr)
            return 2
        except KeyboardInterrupt:
            print_message("Interrompido; execute novamente para continuar.", file=sys.stderr)
            return 130
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.file is not None and (args.resume is None or args.resume is not True):
        parser.error("use -r -f [ARQUIVO]")
    try:
        if args.diagnose:
            return 0 if media.check_tools() else 1
        if args.resume is True and (not args.file or Path(args.file).suffix.casefold() == ".json"):
            return resume_queue(args)
        manifest_path = Path(args.file).expanduser() if args.file else args.validate or args.resume
        manifest = read_manifest(manifest_path) if args.validate else read_input_file(manifest_path)
        destination = args.destination.expanduser() if args.destination else music_directory()
        logs = logs_for_file(manifest_path)
        print_message(f"Remessa: {len(manifest['albums'])} álbuns, {len(manifest['songs'])} músicas | {manifest['format']} | destino: {destination}")
        if args.validate:
            return 0
        if not media.check_tools():
            return 1
        if not args.yes and prompt_input("Você tem autorização para baixar esses itens e deseja continuar? [s/N] ").strip().casefold() not in {"s", "sim"}:
            print_message("Cancelado.")
            return 0
        if args.resume:
            manifest["_auto_names"] = True
            manifest["_ask_missing_name"] = not args.yes
        choose_concurrency(manifest, args)
        return 0 if asyncio.run(execute_batch([(manifest, destination, logs)], offer_repair=not args.yes)) else 1
    except (OSError, ValueError, yaml.YAMLError, json.JSONDecodeError, EOFError) as exc:
        print_message(f"Erro: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print_message("Interrompido; use 'musics -r -f' para continuar.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
