"""Consulta de mixes automáticos e playlists públicas do YouTube."""

from dataclasses import dataclass
import re

from ..processing import media
from .album import parse_playlist_link, playlist_tracks, search_playlists
from .manifest import YOUTUBE_HOSTS


DEFAULT_MIX_LIMIT = 25


@dataclass(frozen=True)
class Mix:
    playlist_id: str
    url: str
    title: str = ""
    channel: str = ""

    def track_limit(self, limit):
        # A rádio pode oferecer novas faixas a cada página.
        if limit is None and self.playlist_id.startswith("RD"):
            return DEFAULT_MIX_LIMIT
        return limit


# Reconstrói o link sem parâmetros de rastreamento, preservando o vídeo de partida da rádio.
def parse_mix_url(url, title="", channel=""):
    link = parse_playlist_link(url)
    if not link:
        return None
    playlist_id, video = link
    if not video and re.fullmatch(r"RD[A-Za-z0-9_-]{11}", playlist_id):
        video = playlist_id[2:]
    if video and playlist_id.startswith("RD"):
        target = f"https://www.youtube.com/watch?v={video}&list={playlist_id}"
    else:
        target = f"https://www.youtube.com/playlist?list={playlist_id}"
    return Mix(playlist_id, target, title, channel)


# Não envia um link incompleto como texto para o mecanismo de busca.
def mix_from_query(query):
    mix = parse_mix_url(query)
    if not mix and ("://" in query or any(query.casefold().startswith(host + "/") for host in YOUTUBE_HOSTS)):
        raise ValueError("informe um link HTTPS do YouTube com o parâmetro list= do mix ou playlist")
    return mix


async def search_mixes(query, log):
    mixes = {}
    for entry in await search_playlists(query, log):
        if not isinstance(entry, dict):
            continue
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            continue
        channel = entry.get("channel") or entry.get("uploader") or ""
        mix = parse_mix_url(entry.get("url"), title.strip(), channel)
        if mix:
            mixes.setdefault(mix.playlist_id, mix)
    return list(mixes.values())


async def read_mix(mix, log, limit):
    playlist = await media.read_youtube_playlist(mix.url, log, limit=limit)
    title = playlist.get("title")
    if not isinstance(title, str) or not title.strip():
        title = mix.title or f"Mix - {mix.playlist_id}"
    # Mostra, exporta e baixa a mesma seleção, mesmo que a rádio repita vídeos.
    entries = (entry for entry in playlist["entries"][:limit]
               if isinstance(entry, dict) and entry.get("live_status") not in ("is_live", "is_upcoming"))
    tracks = {}
    for name, url in playlist_tracks(entries):
        tracks.setdefault(url, name)
    return title.strip(), mix.url, [(name, url) for url, name in tracks.items()]
