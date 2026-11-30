"""Leitura de listas de busca e seleção de vídeos por título e visualizações."""

import csv
import re
import unicodedata

from .metadata import clean_title, search_basename


# Recupera nomes copiados do terminal, que pode cercá-los com aspas simples.
def single_name_cell(row):
    if len(row) == 1:
        return row[0]
    if row[0].startswith("'") and row[-1].endswith("'"):
        return ", ".join(row)
    return None


# Lê os nomes e os álbuns opcionais das faixas a pesquisar.
def read_search_tracks(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        suffix = path.suffix.casefold()
        if suffix == ".txt":
            tracks = [(line.strip(), "") for line in source if not line.lstrip().startswith("#")]
        elif suffix == ".csv":
            rows = [[cell.strip() for cell in row] for row in csv.reader(source)]
            rows = [row for row in rows if any(row)]
            if not rows:
                raise ValueError("o arquivo de busca está vazio")
            header = [cell.casefold().replace("álbum", "album") for cell in rows[0]]
            if header == ["nome"]:
                tracks = [(", ".join(row), "") for row in rows[1:]]
            elif "nome" in header:
                name_column = header.index("nome")
                album_column = header.index("album") if "album" in header else None
                tracks = [
                    (row[name_column], row[album_column] if album_column is not None and album_column < len(row) else "")
                    for row in rows[1:] if name_column < len(row)
                ]
            elif all(single_name_cell(row) is not None for row in rows):
                tracks = [(single_name_cell(row), "") for row in rows]
            else:
                raise ValueError("use uma coluna com os títulos ou informe o cabeçalho nome no CSV")
        else:
            raise ValueError("use um arquivo TXT ou CSV para a busca")
    tracks = [(name, album) for name, album in tracks if name]
    if not tracks:
        raise ValueError("o arquivo de busca está vazio")
    return tracks


# Normaliza palavras para comparar títulos sem depender de acentos ou pontuação.
def search_words(value):
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKD", value.casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", text))


# Retira prefixos e extensões de arquivos copiados para usar somente a informação musical.
def clean_search_query(query):
    query, _ = search_basename(query)
    terms = re.split(r"\s+[-–—]\s+", query, maxsplit=1)
    return " - ".join(term for part in terms if (term := clean_title(part)))


# Compara uma palavra ou expressão completa, incluindo títulos com mais de uma palavra.
def contains_phrase(text, phrase):
    return bool(phrase) and f" {phrase} " in f" {text} "


# Ordena resultados compatíveis pela quantidade de visualizações para escolha automática ou manual.
def ranked_videos(query, entries):
    terms = [search_words(term) for term in re.split(r"\s+[-–—]\s+", clean_search_query(query), maxsplit=1)]
    if not terms[-1]:
        return []
    pairs = [(terms[0], "")] if len(terms) == 1 else [(terms[1], terms[0]), (terms[0], terms[1])]
    matches = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id")
        if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            continue
        if entry.get("live_status") in {"is_live", "is_upcoming"}:
            continue
        video_title = entry.get("title") or ""
        title_words = search_words(video_title)
        track = search_words(entry.get("track"))
        credits = " ".join(search_words(entry.get(key)) for key in ("artist", "channel", "uploader"))
        if not any(
            (contains_phrase(title_words, title) or contains_phrase(track, title))
            and (not artist or contains_phrase(title_words, artist) or contains_phrase(credits, artist))
            for title, artist in pairs
        ):
            continue
        views = entry.get("view_count")
        if video_id not in matches:
            matches[video_id] = {
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "titulo_encontrado": video_title,
                "visualizacoes": views if type(views) is int and views >= 0 else None,
                "channel": entry.get("channel") or entry.get("uploader"),
                "duration": entry.get("duration"),
            }
    return sorted(matches.values(), key=lambda match: match["visualizacoes"] if match["visualizacoes"] is not None else -1, reverse=True)
