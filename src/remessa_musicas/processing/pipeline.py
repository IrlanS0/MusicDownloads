"""Processamento concorrente, conversão e publicação das faixas."""

import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

from . import media
from ..tracks.manifest import unique_song_links, validate_video_link
from ..tracks.metadata import indexed_name, track_names
from .state import (
    assign_indexes,
    completed_song,
    default_retry_path,
    pending_identity,
    prune_sessions,
    read_retry_queue,
    retry_entry,
    state_directory,
    write_state,
)
from ..messages import show_batch_result
from ..terminal import track_log


# Registra a etapa atual para refletir o uso real das filas na barra de progresso.
def song_stage(stages, song, stage):
    if stages is not None:
        stages[song["key"]] = stage


# Baixa e converte uma faixa, respeitando limites e novas tentativas.
async def run_song(song, manifest, destination, download_limit, convert_limit, logs=None, *, stages=None):
    try:
        validate_video_link(song["url"])
    except ValueError as exc:
        name = song["name"] or song["url"] or "(link vazio)"
        track_log(name, f"falha: {exc}", role="error", file=sys.stderr)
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
                track_log(status_name, "consultando informações no YouTube", role="detail")
                async with download_limit:
                    song_stage(stages, song, "download")
                    try:
                        command = ["yt-dlp", "--ignore-config", "--no-playlist", "--skip-download", "--write-info-json", "-o", str(temp / "metadata.%(ext)s")]
                        if manifest["format"] == "mp3":
                            command.append("--write-thumbnail")
                        await media.process([*command, song["url"]], log)
                    except (OSError, RuntimeError) as exc:
                        timed_out = isinstance(exc, media.DownloadTimeout)
                        track_log(status_name, f"consulta incompleta: {exc}",
                                  role="error" if timed_out else "warning", file=sys.stderr)
                    try:
                        info = json.loads((temp / "metadata.info.json").read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        pass
                song_stage(stages, song, "fila")
            if timed_out and not info:
                return {"status": "falhou", "error": "tempo limite da consulta ao YouTube", "repair_link": True}
            title, artist = track_names(info if isinstance(info, dict) else {}, song.get("manual_name") or name)
            if not title:
                error = "título não encontrado; faixa guardada para retomada"
                track_log(status_name, error, role="error", file=sys.stderr)
                return {"status": "falhou", "error": error, "missing_name": True}
            name = indexed_name(song["index"], title, artist)
            tags = ["-metadata", f"title={title}", "-metadata", f"artist={artist}",
                    "-metadata", f"album={song['album']}", "-metadata", f"track={song['index']}"]
        for attempt in range(1, manifest["config"]["attempts"] + 1):
            downloading = True
            try:
                track_log(name, f"download (tentativa {attempt})", role="detail")
                async with download_limit:
                    song_stage(stages, song, "download")
                    await media.process(["yt-dlp", "--ignore-config", "--no-playlist", "--no-overwrites", "--concurrent-fragments", "1", "-f", "bestaudio/best", "-o", str(temp / "audio.%(ext)s"), song["url"]], log)
                song_stage(stages, song, "fila")
                candidates = [p for p in temp.glob("audio.*") if p.is_file() and not p.name.endswith((".part", ".ytdl")) and p.stat().st_size > 0]
                if len(candidates) != 1:
                    raise RuntimeError("download não produziu exatamente um arquivo de áudio")
                source = candidates[0]
                downloading = False
                async with convert_limit:
                    song_stage(stages, song, "conversao")
                    track_log(name, "conversão", role="detail")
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
                track_log(name, f"concluído: {target}", role="success")
                return {"status": "concluido", "album": song["album"], "file": target.name, "seconds": round(time.monotonic() - started, 1)}
            except asyncio.CancelledError:
                raise
            except (OSError, RuntimeError) as exc:
                song_stage(stages, song, "fila")
                error = str(exc)
                track_log(name, f"falha: {error}", role="error", file=sys.stderr)
                if not isinstance(exc, media.DownloadTimeout) and attempt < manifest["config"]["attempts"] and not (album_destination / (name + ("." + manifest["format"] if manifest["format"] != "original" else ""))).exists():
                    await asyncio.sleep(manifest["config"]["delay"] * attempt)
                    continue
                return {"status": "falhou", "error": error, "attempts": attempt,
                        "repair_link": downloading, "title": title}


# Coordena as tarefas concorrentes, a retomada e a persistência dos resultados.
async def execute(manifest, destination, resume, logs=None, *, stages=None):
    state_root = state_directory().resolve()
    if any((destination / song["album"]).resolve().is_relative_to(state_root) for song in manifest["songs"]):
        raise ValueError(f"escolha um destino de áudio fora do diretório de estado: {state_root}")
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
    retry_path = manifest.get("_retry_file") or default_retry_path()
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
    if stages is not None:
        stages.clear()
        stages.update({song["key"]: "fila" for song in songs})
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
            track_log(song["name"] or previous["file"], "já concluído", role="success")
            song_stage(stages, song, "concluido")
            queue["items"].remove(retry_entry(song, manifest, destination, logs))
            write_state(retry_path, queue)
            continue
        tasks.append(asyncio.create_task(named_task(song, manifest, destination, dl_limit, cv_limit, session, stages)))
    try:
        for future in asyncio.as_completed(tasks):
            song, result = await future
            if "index" in song:
                result["index"] = song["index"]
            if result["status"] == "concluido":
                result.update(source_url=song["url"], source_name=song["name"], destination=str(destination.resolve()))
            state[song["key"]] = result
            song_stage(stages, song, result["status"])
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
    show_batch_result(counts["concluido"], counts["falhou"], state_path, session, retry_path if queue["items"] else None)
    return not counts["falhou"]


# Associa o resultado assíncrono à faixa que o produziu.
async def named_task(song, manifest, destination, dl_limit, cv_limit, logs, stages):
    try:
        result = await run_song(song, manifest, destination, dl_limit, cv_limit, logs, stages=stages)
    except OSError as exc:
        name = song["name"] or song["url"]
        track_log(name, f"falha: {exc}", role="error", file=sys.stderr)
        result = {"status": "falhou", "error": str(exc)}
    return song, result
