"""Persistência dos resultados, das pendências e dos índices reservados."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import NamedTemporaryFile

from ..tracks.manifest import integer, song_key, validate_manifest


# Usa o diretório XDG de estado, com o padrão definido pelo XDG para valores ausentes ou relativos.
def state_directory() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not base.is_absolute():
        base = Path.home() / ".local" / "state"
    return base / "musicdownloads"


# Localiza a fila automática compartilhada entre os diretórios de trabalho.
def default_retry_path() -> Path:
    return state_directory() / "retomada.json"


# Serializa o acesso à fila no Ubuntu sem deixar um arquivo de bloqueio no disco.
@contextmanager
def lock_state():
    state = state_directory()
    state.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        from fcntl import LOCK_EX, LOCK_NB, flock

        fd = os.open(state.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                flock(fd, LOCK_EX | LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("outra operação do MusicDownloads está em andamento") from exc
            if state.is_symlink():
                raise ValueError(f"diretório de estado inválido: {state}")
            yield state
        finally:
            os.close(fd)
    else:
        if state.is_symlink():
            raise ValueError(f"diretório de estado inválido: {state}")
        yield state


# Grava o relatório substituindo o arquivo anterior atomicamente.
def write_state(path: Path, data: dict):
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    staged = Path(temporary.name)
    try:
        with temporary:
            json.dump(data, temporary, indent=2, ensure_ascii=False)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


# Usa o primeiro índice livre de cada álbum e preserva as reservas das pendências.
def assign_indexes(songs, queue, destination, logs, state):
    base = str(destination.resolve())
    log_base = str(logs.resolve())
    reserved = {}
    pending = {}
    for item in queue["items"]:
        if item["destination"] != base or not item.get("index"):
            continue
        album = item["album"]
        reserved.setdefault(album, set()).add(item["index"])
        if item["logs"] == log_base:
            pending[(album, item["name"], item.get("original_url", item["url"]))] = item
    indexed = []
    scanned = set()
    next_index = {}
    for original in songs:
        song = dict(original)
        album = song["album"]
        item = pending.get((album, song["name"], song.get("original_url", song["url"])), {})
        for field in ("index", "manual_name", "original_url"):
            if field in item:
                song.setdefault(field, item[field])
        if "original_url" in item and "original_url" not in original:
            song["url"] = item["url"]
        if album not in scanned:
            folder = destination / album
            used = reserved.setdefault(album, set())
            if folder.is_dir():
                for path in folder.iterdir():
                    match = re.match(r"^([0-9]{1,19}) - ", path.name)
                    if match and path.is_file():
                        used.add(int(match[1]))
            scanned.add(album)
        if "index" not in song:
            used = reserved[album]
            previous = state.get(song["key"])
            saved_index = previous.get("index") if isinstance(previous, dict) else None
            if type(saved_index) is int and saved_index > 0 and saved_index not in used:
                song["index"] = saved_index
            else:
                number = next_index.get(album, 1)
                while number in used:
                    number += 1
                song["index"] = number
                next_index[album] = number + 1
        reserved[album].add(song["index"])
        indexed.append(song)
    return indexed


# Confere se o arquivo registrado existe e pertence à faixa do relatório.
def completed_song(song, previous, destination):
    if not isinstance(previous, dict) or previous.get("status") != "concluido" or previous.get("album") != song["album"]:
        return False
    base = str(destination.resolve())
    if previous.get("destination", base) != base:
        return False
    file = previous.get("file")
    if not isinstance(file, str) or Path(file).name != file or "/" in file or "\\" in file:
        return False
    index = previous.get("index")
    expected = file.startswith(f"{index} - ") if index else file == song["name"] + Path(file).suffix
    return expected and (destination / song["album"] / file).is_file()


# Guarda a faixa, suas configurações e o destino necessários para uma nova tentativa.
def retry_entry(song, manifest, destination, logs):
    return {"album": song["album"], "name": song["name"], "url": song["url"],
            "format": manifest.get("format", "mp3"), "quality": manifest.get("quality", 192),
            "config": manifest["config"], "destination": str(destination.resolve()), "logs": str(logs.resolve()),
            **{field: song[field] for field in ("index", "manual_name", "original_url") if field in song}}


# Identifica a pendência mesmo depois de corrigir o link.
def pending_identity(item):
    return (item["album"], item["name"], item.get("original_url", item["url"]),
            item["destination"], item["logs"], item["format"], item["quality"])


# Lê a fila persistente sem descartar itens de outras remessas.
def read_retry_queue(path):
    if not path.exists():
        return {"version": 1, "items": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("items"), list):
        raise ValueError("arquivo de retomada inválido")
    for item in data["items"]:
        if not isinstance(item, dict) or not all(key in item for key in ("album", "name", "url", "format", "quality", "config", "destination", "logs")):
            raise ValueError("item inválido no arquivo de retomada")
        if "index" in item:
            integer(item["index"], "índice", 1, sys.maxsize)
    return data


# Reconstrói uma remessa validada a partir de um item da fila de retomada.
def manifest_from_retry(item):
    config = item["config"]
    if not isinstance(config, dict):
        raise ValueError("configuração de retomada inválida")
    manifest = validate_manifest({"formato": item["format"], "qualidade": item["quality"],
        "execucao": {"tentativas": config.get("attempts", 3), "intervalo_tentativas": config.get("delay", 3)},
        "albuns": [{"nome": item["album"], "musicas": [{"nome": item["name"], "url": item["url"]}]}]},
        allow_invalid_links=True)
    song = manifest["songs"][0]
    for field in ("index", "manual_name", "original_url"):
        if field in item:
            song[field] = item[field]
    if "original_url" in song:
        song["key"] = song_key(song["album"], song["name"], song["original_url"])
    return manifest


# Conserva as três sessões mais recentes e remove apenas diretórios de sessão antigos.
def prune_sessions(sessions: Path):
    previous = sorted((path for path in sessions.iterdir() if path.is_dir() and not path.is_symlink()), reverse=True)
    for old in previous[3:]:
        shutil.rmtree(old)
