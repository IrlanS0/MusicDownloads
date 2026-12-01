"""Leitura das solicitações e identificação dos áudios para remoção."""

import csv
import json
from pathlib import Path
import re
import sys

import yaml

from .manifest import safe_name, song_key, video_identity
from .metadata import clean_title
from .search import search_words
from ..terminal import print_message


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


# Planeja a remoção validando álbuns, extensões e correspondências.
def removal_targets(rows, base):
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
    return targets
