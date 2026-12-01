"""Leitura, validação e normalização das listas de faixas."""

import csv
import hashlib
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlparse

import yaml

from ..terminal import log_message


FORMATS = {"mp3", "m4a", "opus", "original"}
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"}
DEFAULT_DOWNLOADS = 5
DEFAULT_CONVERSIONS = 2


# Valida apenas se a quantidade de tarefas é um inteiro positivo.
def positive_concurrency(value, label):
    if type(value) is not int or value < 1:
        raise ValueError(f"{label}: informe um inteiro maior ou igual a 1.")
    return value


# Identifica o vídeo independentemente do domínio, da playlist e de parâmetros extras.
def video_identity(url):
    try:
        parsed = urlparse(url.strip())
        if parsed.scheme != "https" or parsed.hostname not in YOUTUBE_HOSTS or parsed.username or parsed.password:
            return "url", url.strip()
    except ValueError:
        return "url", url.strip()
    parts = parsed.path.strip("/").split("/")
    video = None
    if parsed.hostname == "youtu.be" and len(parts) == 1:
        video = parts[0]
    elif parsed.path.rstrip("/") == "/watch":
        video = parse_qs(parsed.query).get("v", [None])[0]
    elif len(parts) == 2 and parts[0] in {"shorts", "embed", "live"}:
        video = parts[1]
    return ("video", video) if video else ("url", url.strip())


# Exige um vídeo específico antes de enviar o link ao yt-dlp.
def validate_video_link(url):
    kind, value = video_identity(url)
    if kind != "video" or not re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        raise ValueError("informe um link HTTPS direto de um vídeo do YouTube, com ID de 11 caracteres")


# Gera uma chave estável para a faixa a partir do álbum, do nome e do link.
def song_key(album, name, url):
    return hashlib.sha256((album + "\0" + name + "\0" + url).encode()).hexdigest()[:16]


# Mantém o primeiro link de cada vídeo no mesmo álbum e avisa sobre os demais.
def unique_song_links(songs):
    seen = set()
    kept, ignored = [], []
    for song in songs:
        kind, value = video_identity(song["url"])
        key = (song.get("destination", ""), song["album"].casefold(), kind, value)
        if kind != "video" or not re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
            key += (song["name"],)
        if key in seen:
            log_message(f"Aviso: álbum {song['album']}: link repetido em '{song['name'] or song['url']}'; ignorado (primeira ocorrência mantida).", file=sys.stderr)
            ignored.append(song)
        else:
            seen.add(key)
            kept.append(song)
    return kept, ignored


# Valida e sanitiza nomes de arquivos e pastas.
def safe_name(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("nome/pasta deve ser texto não vazio")
    if value in {".", ".."} or value.startswith(".") or "/" in value or "\\" in value:
        raise ValueError(f"nome/pasta inseguro: {value!r}")
    cleaned = re.sub(r'[\x00-\x1f<>:"|?*]', "_", value).strip().rstrip(". ")
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError(f"nome/pasta inválido: {value!r}")
    return cleaned[:160]


# Confere se um valor inteiro está dentro dos limites permitidos.
def integer(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} deve ser inteiro entre {low} e {high}")
    return value


# Lê a remessa YAML e valida seus itens e configurações.
def read_manifest(path: Path, *, allow_invalid_links=False) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return validate_manifest(data, allow_invalid_links=allow_invalid_links)


# Valida a estrutura de uma remessa, independentemente da origem dos dados.
def validate_manifest(data: dict, *, allow_invalid_links=False) -> dict:
    if not isinstance(data, dict):
        raise ValueError("a remessa deve ser um objeto YAML")
    if "pasta" in data or "musicas" in data:
        raise ValueError("formato antigo: use 'albuns' com 'nome' e 'musicas' em cada álbum")
    fmt = data.get("formato", "mp3")
    if fmt not in FORMATS:
        raise ValueError(f"formato deve ser um de {', '.join(sorted(FORMATS))}")
    quality = integer(data.get("qualidade", 192), "qualidade", 32, 320)
    config = data.get("execucao", {})
    if not isinstance(config, dict):
        raise ValueError("execucao deve ser um objeto")
    limits = {
        "downloads": positive_concurrency(config.get("downloads_simultaneos", DEFAULT_DOWNLOADS), "downloads_simultaneos"),
        "conversions": positive_concurrency(config.get("conversoes_simultaneas", DEFAULT_CONVERSIONS), "conversoes_simultaneas"),
        "attempts": integer(config.get("tentativas", 3), "tentativas", 1, 10),
        "delay": integer(config.get("intervalo_tentativas", 3), "intervalo_tentativas", 0, 60),
    }
    albums = data.get("albuns")
    if not isinstance(albums, list) or not albums:
        raise ValueError("albuns deve ser uma lista não vazia")
    songs = []
    seen_albums = set()
    album_names = []
    for album_index, album_data in enumerate(albums, 1):
        if not isinstance(album_data, dict):
            raise ValueError(f"álbum {album_index}: esperado nome e lista de músicas")
        album = safe_name(album_data.get("nome"))
        if album.casefold() in seen_albums:
            raise ValueError(f"álbum {album_index}: nome repetido: {album}")
        seen_albums.add(album.casefold())
        album_names.append(album)
        rows = album_data.get("musicas")
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"álbum {album}: musicas deve ser uma lista não vazia")
        seen_names = set()
        for idx, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                raise ValueError(f"álbum {album}, item {idx}: esperado nome e url")
            raw_name = row.get("nome")
            name = "" if raw_name is None or isinstance(raw_name, str) and not raw_name.strip() else safe_name(raw_name)
            if name and name.casefold() in seen_names:
                log_message(f"Aviso: álbum {album}, item {idx}: música repetida '{name}'; ignorada (primeira ocorrência mantida).", file=sys.stderr)
                continue
            url = row.get("url")
            if url is None and allow_invalid_links:
                url = ""
            if not isinstance(url, str):
                raise ValueError(f"álbum {album}, item {idx}: URL inválida")
            if not allow_invalid_links:
                parsed = urlparse(url)
                if parsed.scheme != "https" or parsed.hostname not in YOUTUBE_HOSTS or parsed.username or parsed.password:
                    raise ValueError(f"álbum {album}, item {idx}: somente URLs HTTPS do YouTube são aceitas")
            if name:
                seen_names.add(name.casefold())
            key = song_key(album, name, url)
            songs.append({"album": album, "name": name, "url": url, "key": key})
    songs, _ = unique_song_links(songs)
    return {"albums": album_names, "format": fmt, "quality": quality, "config": limits, "songs": songs}


# Monta uma remessa a partir de linhas inseridas no terminal ou importadas.
def manifest_from_rows(rows, *, allow_invalid_links=False):
    albums = {}
    for album, name, url in rows:
        label = album.strip()
        key = label.casefold()
        albums.setdefault(key, {"nome": label, "musicas": []})["musicas"].append({"nome": name.strip(), "url": url.strip()})
    return validate_manifest({"albuns": list(albums.values())}, allow_invalid_links=allow_invalid_links)


# Importa faixas de um CSV com cabeçalho ou de um TXT separado por barras verticais.
def read_song_list(path: Path, *, allow_invalid_links=False):
    rows = []
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        if path.suffix.casefold() == ".csv":
            reader = csv.DictReader(source)
            fields = {field.strip().casefold(): field for field in reader.fieldnames or []}
            if not {"album", "url"} <= fields.keys():
                raise ValueError("CSV: o cabeçalho deve conter album e url; nome é opcional")
            has_review_status = "consulta" in fields and "status" in fields
            for line, row in enumerate(reader, 2):
                if None in row or row[fields["album"]] is None or (row[fields["url"]] is None and not allow_invalid_links):
                    raise ValueError(f"CSV, linha {line}: esperado álbum e URL")
                url = row[fields["url"]] or ""
                if has_review_status and row[fields["status"]] == "pulada" and not url.strip():
                    continue
                rows.append((row[fields["album"]], row.get(fields.get("nome")) or "", url))
        elif path.suffix.casefold() == ".txt":
            for line, content in enumerate(source, 1):
                content = content.strip()
                if not content or content.startswith("#"):
                    continue
                fields = [field.strip() for field in content.split("|")]
                if len(fields) == 2:
                    rows.append((fields[0], "", fields[1]))
                elif len(fields) == 3:
                    rows.append(tuple(fields))
                else:
                    raise ValueError(f"TXT, linha {line}: esperado álbum | URL ou álbum | nome | URL")
        else:
            raise ValueError("a lista de músicas deve ter extensão .csv ou .txt")
    if not rows:
        raise ValueError("a lista de músicas está vazia")
    return manifest_from_rows(rows, allow_invalid_links=allow_invalid_links)
