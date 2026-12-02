"""Diagnóstico e execução dos programas externos usados para processar áudio."""

import asyncio
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

from ..terminal import log_message, print_message


METADATA_TIMEOUT = 45
DOWNLOAD_TIMEOUT = 300


class DownloadTimeout(RuntimeError):
    """O yt-dlp excedeu o prazo da etapa em execução."""


# Verifica as ferramentas externas necessárias ao processamento.
def check_tools():
    missing = []
    for name in ("yt-dlp", "ffmpeg", "ffprobe"):
        binary = shutil.which(name)
        if not binary:
            missing.append(name)
            print_message(f"{name}: ausente")
            continue
        result = subprocess.run([binary, "--version" if name == "yt-dlp" else "-version"], capture_output=True, text=True, timeout=10)
        print_message(f"{name}: {result.stdout.splitlines()[0] if result.stdout else 'versão desconhecida'}")
    runtimes = [name for name in ("deno", "node", "bun", "qjs") if shutil.which(name)]
    print_message("runtime JavaScript: " + (", ".join(runtimes) if runtimes else "ausente; suporte YouTube pode falhar"))
    return not missing


# Executa uma ferramenta externa e encerra o processo se a tarefa for cancelada.
async def process(command: list[str], log: Path, *, stdout=None):
    timeout = None
    if command[0] == "yt-dlp":
        timeout = METADATA_TIMEOUT if "--skip-download" in command or "--flat-playlist" in command else DOWNLOAD_TIMEOUT
        command = [command[0], "--socket-timeout", "20", *command[1:]]
    with log.open("ab") as output:
        separate_group = timeout is not None and os.name == "posix"
        proc = await asyncio.create_subprocess_exec(
            *command, stdout=stdout if stdout is not None else output,
            stderr=output if stdout is not None else asyncio.subprocess.STDOUT, start_new_session=separate_group
        )
        try:
            code = await asyncio.wait_for(proc.wait(), timeout)
        except (asyncio.CancelledError, TimeoutError) as exc:
            try:
                if separate_group:
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            if isinstance(exc, TimeoutError):
                message = f"yt-dlp excedeu o prazo de {timeout} s; consulte {log}"
                output.write(f"\n{message}\n".encode())
                raise DownloadTimeout(message) from exc
            raise
    if code:
        raise RuntimeError(f"{Path(command[0]).name} terminou com código {code}; consulte {log}")


# Lê os metadados de uma busca ou playlist do YouTube.
async def read_youtube_entries(target, log, *, limit=None):
    command = ["yt-dlp", "--ignore-config", "--flat-playlist", "--dump-single-json", "--skip-download"]
    if limit is not None:
        command.extend(["--playlist-end", str(limit)])
    with tempfile.TemporaryFile() as output:
        await process([*command, target], log, stdout=output)
        output.seek(0)
        payload = json.load(output)
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        raise ValueError("formato inesperado na resposta do yt-dlp")
    return payload["entries"]


# Incorpora a miniatura como capa do MP3, mantendo o áudio se a imagem falhar.
async def attach_cover(audio, temp, log):
    picture = next((path for path in sorted(temp.glob("metadata.*"))
                    if path.suffix.casefold() in {".jpg", ".jpeg", ".png", ".webp", ".avif"}), None)
    if picture is None:
        return audio
    cover = temp / "capa.jpg"
    covered = temp / "com-capa.mp3"
    try:
        ffmpeg = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
        # O limite de um quadro vale só para gerar a imagem. No MP3 ele corta o áudio.
        await process([*ffmpeg, "-threads", "1", "-i", str(picture), "-map", "0:v:0",
                       "-c:v", "mjpeg", "-frames:v", "1", "-threads:v", "1",
                       "-update", "1", str(cover)], log)
        await process([*ffmpeg, "-i", str(audio), "-i", str(cover),
                       "-map", "0:a:0", "-map", "1:v:0", "-c", "copy",
                       "-map_metadata", "0", "-disposition:v", "attached_pic",
                       "-metadata:s:v", "comment=Cover (front)", "-id3v2_version", "3", str(covered)], log)
        if covered.is_file() and covered.stat().st_size:
            return covered
    except (OSError, RuntimeError) as exc:
        log_message(f"Aviso: não foi possível incorporar a capa: {exc}", file=sys.stderr)
    return audio
