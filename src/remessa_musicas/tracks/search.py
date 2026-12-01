"""Leitura de listas de busca e seleção de vídeos por título e visualizações."""

import asyncio
import csv
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata

from ..processing import media
from .manifest import safe_name
from .metadata import clean_title, search_basename
from ..terminal import log_message


SEARCH_LIMIT = 15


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


# Prioriza correspondências e inclui outras opções do YouTube na revisão manual.
def ranked_videos(query, entries, *, review=False):
    terms = [search_words(term) for term in re.split(r"\s+[-–—]\s+", clean_search_query(query), maxsplit=1)]
    if not terms[-1]:
        return []
    pairs = [(terms[0], "")] if len(terms) == 1 else [(terms[1], terms[0]), (terms[0], terms[1])]
    matches, alternatives = [], []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id")
        if not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id) or video_id in seen:
            continue
        if entry.get("live_status") in {"is_live", "is_upcoming"}:
            continue
        video_title = entry.get("title") or ""
        title_words = search_words(video_title)
        track = search_words(entry.get("track"))
        credits = " ".join(search_words(entry.get(key)) for key in ("artist", "channel", "uploader"))
        compatible = any(
            (contains_phrase(title_words, title) or contains_phrase(track, title))
            and (not artist or contains_phrase(title_words, artist) or contains_phrase(credits, artist))
            for title, artist in pairs
        )
        if not compatible and not review:
            continue
        seen.add(video_id)
        views = entry.get("view_count")
        options = matches if compatible else alternatives
        options.append({
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "titulo_encontrado": video_title,
            "visualizacoes": views if type(views) is int and views >= 0 else None,
            "channel": entry.get("channel") or entry.get("uploader"),
            "duration": entry.get("duration"),
        })
    matches.sort(key=lambda match: match["visualizacoes"] if match["visualizacoes"] is not None else -1, reverse=True)
    return (matches + alternatives)[:SEARCH_LIMIT]


# Registra o link, o título e as visualizações do vídeo escolhido.
def selected_video(row, match):
    fields = {field: match[field] for field in ("url", "titulo_encontrado", "visualizacoes")}
    return {**row, **fields, "status": "encontrada"}


# Preserva títulos pesquisados que contenham separadores de caminho.
def clean_search_name(name):
    return safe_name(name.replace("/", "_").replace("\\", "_").strip().lstrip(".").strip() or "Faixa")


# Consulta títulos em paralelo, preservando a ordem da lista no resultado.
async def search_songs(names, log, concurrency, *, review=False):
    limit = asyncio.Semaphore(concurrency)

    # Busca uma faixa no YouTube e devolve a seleção ou as opções para revisão.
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
                matches = ranked_videos(name, payload["entries"], review=review)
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
