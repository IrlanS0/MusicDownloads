"""Limpeza dos arquivos de estado e logs do aplicativo."""

import os
from pathlib import Path
import shutil
import stat


# Exibe falhas de leitura da pasta em vez de ignorá-las durante a limpeza.
def _cache_walk_error(error):
    if not isinstance(error, FileNotFoundError):
        raise error


# Apaga os arquivos do estado ou, com force, remove também os diretórios.
def clear_cache(path: Path, *, force: bool) -> None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(mode):
        raise ValueError(f"diretório de estado inválido: {path}")
    if force:
        shutil.rmtree(path)
        return

    # Opera a partir dos descritores para não seguir links trocados durante a limpeza.
    for _, directories, files, fd in os.fwalk(path, onerror=_cache_walk_error):
        for name in directories + files:
            try:
                if not stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                    os.unlink(name, dir_fd=fd)
            except FileNotFoundError:
                continue
