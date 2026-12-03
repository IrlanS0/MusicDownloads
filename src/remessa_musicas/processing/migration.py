"""Importação do estado de instalações que gravavam no diretório de trabalho."""

import filecmp
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile

from .state import pending_identity, read_retry_queue, write_state


# Reconhece os diretórios de remessa, busca e álbum criados nas versões anteriores.
def _legacy_batches(root):
    for batch in root.iterdir():
        if batch.is_symlink() or not batch.is_dir():
            continue
        if batch.name in {"find", "find-album"} or re.fullmatch(r".+-[0-9a-f]{8}|add-[0-9a-f]{16}", batch.name):
            yield batch
        if batch.name == "find-album":
            for album in batch.iterdir():
                if not album.is_symlink() and album.is_dir() and re.fullmatch(r"album-[0-9a-f]{16}", album.name):
                    yield album


# Encontra apenas os arquivos de log de uma remessa, sem atravessar links.
def _legacy_logs(batch):
    yield batch / "busca.log"
    sessions = batch / "sessoes"
    if sessions.is_symlink() or not sessions.is_dir():
        return
    for session in sessions.iterdir():
        if session.is_symlink() or not session.is_dir() or not re.fullmatch(r"\d{8}T\d{12}Z-\d+", session.name):
            continue
        for track in session.iterdir():
            if not track.is_symlink() and track.is_dir() and re.fullmatch(r"[0-9a-f]{16}", track.name):
                yield track / "execucao.log"


# Junta relatórios válidos e dá prioridade aos resultados já no diretório de estado.
def _import_report(source, target):
    try:
        old = json.loads(source.read_text(encoding="utf-8"))
    except ValueError:
        return False
    if not isinstance(old, dict) or any(
        not isinstance(row, dict) or row.get("status") not in ("concluido", "falhou") for row in old.values()
    ):
        return False
    try:
        current = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else {}
    except ValueError:
        return _archive_conflict(source, target)
    if not isinstance(current, dict):
        return _archive_conflict(source, target)
    merged = old | current
    if not target.is_file() or merged != current:
        target.parent.mkdir(parents=True, exist_ok=True)
        write_state(target, merged)
    conflict = any(key in current and current[key] != row for key, row in old.items())
    return not conflict or _archive_conflict(source, target)


# Publica o arquivo somente após terminar a cópia e preserva versões existentes.
def _copy_file(source, target):
    if target.is_symlink():
        return False
    if target.exists():
        return target.is_file() and filecmp.cmp(source, target, shallow=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
        staged = Path(temporary.name)
        try:
            with source.open("rb") as original:
                shutil.copyfileobj(original, temporary)
            temporary.close()
            os.replace(staged, target)
        finally:
            staged.unlink(missing_ok=True)
    return True


# Preserva a versão antiga ao lado do arquivo atual sem sobrescrever nenhum deles.
def _archive_conflict(source, target):
    with source.open("rb") as original:
        digest = file_digest(original, "sha256").hexdigest()[:16]
    archive = target.with_name(f"{target.stem}-anterior-{digest}{target.suffix}")
    return _copy_file(source, archive)


# Preserva tanto o log atual quanto um log antigo diferente.
def _import_log(source, target):
    return _copy_file(source, target) or _archive_conflict(source, target)


# Copia a fila para o novo local, preservando as pendências já atualizadas.
def _import_queue(source, target, legacy):
    try:
        old = read_retry_queue(source)
        migrated = {}
        state = target.parent.resolve()
        for item in old["items"]:
            logs = Path(item["logs"])
            if logs.is_relative_to(legacy) and ".." not in logs.parts:
                item = {**item, "logs": str(state / logs.relative_to(legacy))}
            migrated.setdefault(pending_identity(item), item)
    except (TypeError, ValueError):
        return False

    current = read_retry_queue(target)
    known = {pending_identity(item) for item in current["items"]}
    items = current["items"] + [item for identity, item in migrated.items() if identity not in known]
    if not target.is_file() or items != current["items"]:
        target.parent.mkdir(parents=True, exist_ok=True)
        write_state(target, {**current, "items": items})
    return True


# Importa os artefatos reconhecidos do diretório atual quando têm um destino seguro.
def migrate_legacy_state(state_directory: Path):
    legacy = Path.cwd().resolve() / "downloads"
    if legacy.is_symlink() or not legacy.is_dir() or legacy.resolve() == state_directory.resolve():
        return

    artifacts = []
    for batch in _legacy_batches(legacy):
        artifacts.append((batch / "resultado.json", _import_report))
        artifacts.extend((log, _import_log) for log in _legacy_logs(batch))
    artifacts.append((legacy / "retomada.json", None))

    moved_from = set()
    for source, importer in artifacts:
        if source.is_symlink() or not source.is_file():
            continue
        target = state_directory / source.relative_to(legacy)
        if any(path.is_symlink() for path in (target, *target.parents) if path.is_relative_to(state_directory)):
            continue
        before = source.lstat()
        imported = importer(source, target) if importer else _import_queue(source, target, legacy)
        if imported:
            try:
                after = source.lstat()
                if not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns:
                    continue
                source.unlink()
            except FileNotFoundError:
                continue
            moved_from.update(parent for parent in source.parents if parent.is_relative_to(legacy))

    for parent in sorted(moved_from, key=lambda path: len(path.parts), reverse=True):
        try:
            parent.rmdir()
        except OSError:
            pass
