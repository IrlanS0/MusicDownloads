"""Busca de álbuns e preparação das faixas de playlists públicas do YouTube."""

import csv
from itertools import count
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from ..processing import media
from .manifest import YOUTUBE_HOSTS
from .search import SEARCH_LIMIT, clean_search_name, contains_phrase, search_words


# Aceita apenas um identificador de lista em links HTTPS do YouTube.
def parse_playlist_link(url):
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.netloc not in YOUTUBE_HOSTS:
        return None
    params = parse_qs(parsed.query, keep_blank_values=True)
    lists = params.get("list", [])
    if len(lists) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]+", lists[0]):
        return None
    if parsed.netloc == "youtu.be":
        video = parsed.path.removeprefix("/")
    elif parsed.path == "/watch":
        video = params.get("v", [""])[0]
    elif parsed.path == "/playlist":
        video = None
    else:
        return None
    if video is not None and not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        return None
    return lists[0], video


def youtube_playlist_id(url):
    link = parse_playlist_link(url)
    return link[0] if link and link[1] is None else None


# Prioriza o artista informado, o título exato e as playlists de lançamento.
def select_album_playlist(query, entries):
    terms = re.split(r"\s+[-–—]\s+", query, maxsplit=1)
    album = search_words(terms[-1])
    artist = search_words(terms[0]) if len(terms) == 2 else ""
    candidates = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = search_words(entry.get("title"))
        if not contains_phrase(name, album):
            continue
        playlist_id = youtube_playlist_id(entry.get("url"))
        if playlist_id is None:
            continue
        credits = " ".join(search_words(entry.get(field)) for field in ("channel", "uploader"))
        rank = (contains_phrase(f"{name} {credits}", artist), name == album, playlist_id.startswith("OLAK"))
        candidates.append((rank, playlist_id, entry["title"]))
    if candidates:
        _, playlist_id, title = max(candidates, key=lambda item: item[0])
        return title, f"https://www.youtube.com/playlist?list={playlist_id}"
    return None


# Converte as entradas da playlist em uma lista ordenada de títulos e links de vídeo.
def playlist_tracks(entries):
    tracks = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("ie_key") not in (None, "Youtube"):
            continue
        video_id = entry.get("id")
        title = entry.get("title")
        if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            continue
        if not isinstance(title, str) or not title.strip():
            continue
        if entry.get("availability") in ("private", "needs_auth") or title in {"[Private video]", "[Deleted video]"}:
            continue
        tracks.append((title, f"https://www.youtube.com/watch?v={video_id}"))
    return tracks


# Restringe a busca de álbuns e mixes a playlists públicas.
async def search_playlists(query, log):
    params = urlencode({"search_query": query, "sp": "EgIQAw=="})
    return await media.read_youtube_entries(f"https://www.youtube.com/results?{params}", log, limit=SEARCH_LIMIT)


# Localiza uma playlist de álbum e consulta as faixas na ordem publicada.
async def search_album(query, log):
    results = await search_playlists(query, log)
    selected = select_album_playlist(query, results)
    if selected is None:
        return None
    title, url = selected
    entries = await media.read_youtube_entries(url, log)
    return title, url, playlist_tracks(entries)


# Prepara as linhas na ordem da playlist e distingue faixas que têm o mesmo título.
def album_rows(title, tracks):
    album = clean_search_name(title).encode("utf-8")[:180].decode("utf-8", errors="ignore").rstrip(". ")
    rows = []
    names = set()
    for name, url in tracks:
        base = clean_search_name(name).rstrip(". ")
        label = base
        for number in count(2):
            if label.casefold() not in names:
                break
            suffix = f" ({number})"
            label = base[:160 - len(suffix)].rstrip(". ") + suffix
        names.add(label.casefold())
        rows.append((album, label, url))
    return rows


# Salva os links em um CSV aceito pelo comando add, preservando arquivos existentes.
def save_album_csv(directory, rows, *, kind="album"):
    album = rows[0][0]
    for number in count(1):
        suffix = f"-{number}" if number > 1 else ""
        path = directory / f"{album}_{kind}{suffix}.csv"
        try:
            output = path.open("x", encoding="utf-8", newline="")
        except FileExistsError:
            continue
        try:
            with output:
                writer = csv.writer(output)
                writer.writerow(("album", "nome", "url"))
                writer.writerows(rows)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path
