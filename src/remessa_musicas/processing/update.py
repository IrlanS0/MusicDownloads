"""Localização do clone e acompanhamento da atualização no terminal."""

import asyncio
from importlib import metadata
import io
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import tomllib
from urllib.parse import urlsplit
from urllib.request import url2pathname

from ..terminal import create_progress, loading_indicator, loading_line, print_message, render_message


def _installed_clone() -> Path | None:
    try:
        direct_url = metadata.distribution("remessa-musicas").read_text("direct_url.json")
        if direct_url:
            url = urlsplit(json.loads(direct_url)["url"])
            if url.scheme == "file" and url.netloc in ("", "localhost"):
                return Path(url2pathname(url.path))
    except (metadata.PackageNotFoundError, OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _update_script(directory: Path) -> Path | None:
    script = directory / "atualizar.sh"
    try:
        if not script.is_file() or script.is_symlink() or not (directory / ".git").exists():
            return None
        # Uma busca global pode encontrar arquivos de outros usuários em discos compartilhados.
        for path in (directory, script):
            info = path.stat()
            if info.st_uid != os.getuid() or info.st_mode & 0o002:
                return None
        manifest_path = directory / "pyproject.toml"
        if not manifest_path.is_file():
            return None
        with manifest_path.open("rb") as manifest:
            project = tomllib.load(manifest).get("project", {})
        if isinstance(project, dict) and project.get("name") == "remessa-musicas":
            return script
    except (OSError, ValueError):
        pass
    return None


def _search_clone(root: Path, excluded: set[Path]) -> Path | None:
    matches = []
    for directory, subdirs, files in os.walk(root):
        path = Path(directory)
        subdirs[:] = [name for name in subdirs if name != ".git" and path / name not in excluded]
        if "atualizar.sh" in files and (script := _update_script(path)):
            matches.append(script)
    if len(matches) > 1:
        paths = "\n".join(str(script.parent) for script in sorted(matches))
        raise ValueError(f"Vários clones do MusicDownloads encontrados. Entre no clone desejado "
                         f"e execute musics update novamente:\n{paths}")
    return matches[0] if matches else None


def find_update_script(search_root: Path = Path("/")) -> Path:
    cwd = Path.cwd()
    for directory in (cwd, *cwd.parents):
        if script := _update_script(directory):
            return script
    installed = _installed_clone()
    if installed and (script := _update_script(installed)):
        return script

    home = Path.home()
    excluded = {Path("/dev"), Path("/proc"), Path("/sys")}
    if script := _search_clone(home, excluded):
        return script
    if home != search_root and (script := _search_clone(search_root, excluded | {home})):
        return script
    raise FileNotFoundError("Clone do MusicDownloads não encontrado. Clone o projeto "
                            "e execute musics update a partir dele.")


# Separa o sinal de progresso da saída do script, inclusive se uma linha for longa.
async def _capture_update_output(stdout, output, progress):
    line_start = True
    while True:
        try:
            line = await stdout.readuntil(b"\n")
        except asyncio.LimitOverrunError as exc:
            output.write(await stdout.readexactly(exc.consumed))
            line_start = False
            continue
        except asyncio.IncompleteReadError as exc:
            output.write(exc.partial)
            return
        if line_start and line == b"musics-update:git\n":
            progress["states"]["git"] = "concluido"
            progress["detail"] = "pipx"
        else:
            output.write(line)
        line_start = True


# Acompanha as etapas do Git e do pipx com a barra de progresso do aplicativo.
async def run_update_with_progress(command):
    progress = create_progress(("git", "pipx"), detail="Git")
    posix = os.name == "posix"
    with tempfile.TemporaryFile() as output:
        async with loading_indicator(progress):
            process = await asyncio.create_subprocess_exec(
                *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                env={**os.environ, "MUSICS_UPDATE_PROGRESS": "1"}, start_new_session=posix,
            )
            try:
                await _capture_update_output(process.stdout, output, progress)
                code = await process.wait()
            except asyncio.CancelledError:
                try:
                    if posix:
                        os.killpg(process.pid, signal.SIGINT)
                    else:
                        process.terminate()
                except ProcessLookupError:
                    pass
                await _capture_update_output(process.stdout, output, progress)
                await process.wait()
                raise
        if code == 0:
            progress["states"].update(git="concluido", pipx="concluido")
            progress["detail"] = "Atualizado"
            print(loading_line(progress, "✓" if progress["unicode"] else "+"), file=sys.stderr)
        else:
            print_message(f"Falha na atualização (código {code}).", role="error", file=sys.stderr)
        stream = sys.stdout if code == 0 else sys.stderr
        output.seek(0)
        encoding = getattr(stream, "encoding", None) or "utf-8"
        with io.TextIOWrapper(output, encoding=encoding, errors="replace", newline=None if code else "") as captured:
            while chunk := captured.read(65536):
                stream.write(render_message(chunk, role="error", file=stream) if code else chunk)
        stream.flush()
    return code
