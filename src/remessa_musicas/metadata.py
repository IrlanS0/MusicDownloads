"""Padronização de títulos e artistas para nomes de arquivos e tags."""

import re


_PROMO = (
    r"official(?:\s+(?:music\s+)?(?:video|audio|lyrics?))?|(?:music\s+)?video\s+official|"
    r"clipe\s+oficial|v[ií]deo\s+oficial|[aá]udio\s+oficial|visuali[sz]er(?:\s+oficial)?|"
    r"lyrics?(?:\s+video)?|(?:com\s+)?letra|legendado|4k|hd"
)
_VERSION = r"ao\s+vivo|ac[uú]stic[oa]|live|acoustic"
_FEATURE = r"(?:feat\.?|ft\.?|featuring|part(?:icipaç[ãa]o)?\.?)"
_FEAT_GROUP = re.compile(rf"\s*[\[(]\s*{_FEATURE}\s+([^\])]+)[\])]", re.I)
_FEAT_TAIL = re.compile(rf"(?:^|\s+){_FEATURE}\s+(.+)$", re.I)
_VERSION_GROUP = re.compile(rf"\s*[\[(]\s*((?:{_VERSION})\b[^\])]*)[\])]", re.I)
_SEPARATOR = re.compile(r"\s+[-–—|]\s+")
_AUDIO_EXTENSION = re.compile(r"\.(?:mp3|m4a|flac|ogg|opus|wav|webm)$", re.I)


# Separa as informações musicais dos detalhes de um nome de arquivo copiado.
def search_basename(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        value = value[1:-1].strip()
    had_extension = bool(_AUDIO_EXTENSION.search(value))
    value = _AUDIO_EXTENSION.sub("", value)
    return re.sub(r"^\d+\s+[-–—]\s+", "", value), had_extension


# Limpa marcadores promocionais e espaços, preservando os qualificadores de versão.
def clean_title(value):
    if not isinstance(value, str):
        return ""
    value = " ".join(value.split())
    value = re.sub(rf"\s*[\[(](?:{_PROMO})[\])]", "", value, flags=re.I)
    suffix = re.compile(rf"(?:\s+|^)(?:[-–—|]\s*)?(?:{_PROMO})$", re.I)
    value = value.strip(" -–—|")
    while suffix.search(value):
        value = suffix.sub("", value).strip(" -–—|")
    return " ".join(value.split())


# Separa a participação para que ela apareça junto aos artistas.
def split_feature(value):
    group = _FEAT_GROUP.search(value)
    if group:
        return _FEAT_GROUP.sub("", value, count=1).strip(), group[1].strip()
    tail = _FEAT_TAIL.search(value)
    if not tail:
        return value, ""
    version = _VERSION_GROUP.search(tail[1])
    remainder = f" ({version[1]})" if version else ""
    feature = _VERSION_GROUP.sub("", tail[1]).strip()
    return value[:tail.start()].rstrip() + remainder, feature


# Usa os créditos para identificar o artista em qualquer lado do título do vídeo.
def track_names(info, fallback):
    video = clean_title(info.get("title"))
    artists = info.get("artists")
    artist = ", ".join(artist.strip() for artist in artists if isinstance(artist, str) and artist.strip()) if isinstance(artists, list) else ""
    artist = artist or clean_title(info.get("artist"))
    fallback_title, copied_filename = search_basename(fallback or "")
    fallback_artist = ""
    if copied_filename:
        fallback_parts = _SEPARATOR.split(fallback_title)
        if len(fallback_parts) > 1:
            fallback_title = " - ".join(fallback_parts[:-1])
            fallback_artist = clean_title(fallback_parts[-1])
    else:
        fallback_title = fallback
    inferred = video
    prefix_feature = ""
    parts = _SEPARATOR.split(video, maxsplit=1)
    if len(parts) == 2:
        prefix, first_feature = split_feature(parts[0])
        suffix, last_feature = split_feature(parts[1])
        channel = re.sub(r"\s+-\s+Topic$", "", clean_title(info.get("channel")), flags=re.I)
        credited = (artist or fallback_artist or channel).casefold()
        if credited and suffix.casefold() == credited and prefix.casefold() != credited:
            artist = artist or suffix
            inferred = parts[0]
            prefix_feature = last_feature
        elif not artist or artist.casefold().startswith(prefix.casefold()):
            artist = artist or prefix
            inferred = parts[1]
            prefix_feature = first_feature
    title = clean_title(info.get("track")) or inferred or clean_title(fallback_title)
    artist, artist_feature = split_feature(artist or fallback_artist)
    title, title_feature = split_feature(title)
    _, video_feature = split_feature(inferred)
    # Um campo track estruturado pode omitir a versão indicada no vídeo.
    if title and not re.search(rf"\b(?:{_VERSION})\b", title, re.I):
        version = re.search(rf"(?:[\[(]\s*|\s[-–—]\s)(?:{_VERSION})\b[^\])]*", split_feature(inferred)[0], re.I)
        if version:
            title += f" ({version[0].strip(' [(-–—')})"
    credited = {name.strip().casefold() for name in re.split(r",\s*| feat\. ", artist)}
    for feature in (artist_feature, prefix_feature, title_feature, video_feature):
        if feature and feature.casefold() not in credited:
            artist = f"{artist} feat. {feature}" if artist else feature
            credited.add(feature.casefold())
    return title, artist or "Artista desconhecido"


# Limita cada parte para manter o nome completo compatível com sistemas de arquivos.
def indexed_name(index, title, artist):
    parts = []
    for value, limit in ((title, 130), (artist, 90)):
        safe = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", value).strip(" .")
        parts.append(safe.encode("utf-8")[:limit].decode("utf-8", errors="ignore").rstrip(" .") or "_")
    return f"{index} - {parts[0]} - {parts[1]}"
