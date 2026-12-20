"""Diagnóstico e execução dos programas externos usados para processar áudio."""

import asyncio
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from ..terminal import log_message, plain_text, print_message


METADATA_TIMEOUT = 45
DOWNLOAD_TIMEOUT = 300


class DownloadTimeout(RuntimeError):
    """O yt-dlp excedeu o prazo da etapa em execução."""


# Verifica as ferramentas externas necessárias ao processamento.
def check_tools():
    available = True
    print_message("Diagnóstico de dependências", role="heading", section=True)
    for name in ("yt-dlp", "ffmpeg", "ffprobe"):
        binary = shutil.which(name)
        if not binary:
            available = False
            print_message(f"{name}: ausente", role="error")
            continue
        version_flag = "--version" if name == "yt-dlp" else "-version"
        try:
            result = subprocess.run([binary, version_flag], capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            available = False
            print_message(f"{name}: tempo limite ao consultar a versão", role="error", file=sys.stderr)
            continue
        lines = result.stdout.splitlines()
        role = "success" if lines and result.returncode == 0 else "warning"
        print_message(f"{name}: {lines[0] if lines else 'versão desconhecida'}", role=role)
    runtimes = [name for name in ("deno", "node", "bun", "qjs") if shutil.which(name)]
    if runtimes:
        print_message(f"runtime JavaScript: {', '.join(runtimes)}", role="success")
    else:
        print_message("runtime JavaScript: ausente. O suporte ao YouTube pode falhar.", role="warning")
    return available


# Identifica a etapa para leitura do log sem expor todos os argumentos do subprocesso.
def _process_operation(tool, command):
    if tool == "yt-dlp":
        if "--flat-playlist" in command:
            return "Busca no YouTube"
        if "--skip-download" in command:
            return "Consulta de metadados"
        return "Download de áudio"
    if tool == "ffmpeg":
        if "-frames:v" in command:
            return "Preparação da capa"
        if "attached_pic" in command:
            return "Incorporação da capa"
        return "Conversão de áudio"
    return "Execução da ferramenta"


# Agrupa a saída de cada subprocesso e lê blocos de tamanho limitado.
def _write_process_log(output, captured, heading, status, elapsed):
    output.write(heading)
    captured.seek(0)
    with io.TextIOWrapper(captured, encoding="utf-8", errors="replace") as lines:
        chunk = lines.readline(65536)
        if chunk:
            output.write("Saída da ferramenta:\n")
        while chunk:
            output.write(plain_text(chunk))
            chunk = lines.readline(65536)
    output.write(f"\nResultado: {plain_text(status)}\nDuração: {elapsed:.2f} s\n")


# Executa uma ferramenta externa e encerra o processo se a tarefa for cancelada.
async def process(command: list[str], log: Path, *, stdout=None):
    tool = Path(command[0]).name
    operation = _process_operation(tool, command)
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    heading = f"\n=== {timestamp} ===\nFerramenta: {plain_text(tool)}\nOperação: {operation}\n"
    timeout = None
    if tool == "yt-dlp":
        label = plain_text(command[-1].replace("\n", " ").replace("\r", " "))
        heading += f"Entrada: {label}\n"
        timeout = METADATA_TIMEOUT if "--skip-download" in command or "--flat-playlist" in command else DOWNLOAD_TIMEOUT
        command = [command[0], "--socket-timeout", "20", *command[1:]]
    started = time.monotonic()
    env = {**os.environ, "NO_COLOR": "1", "AV_LOG_FORCE_NOCOLOR": "1"}
    with log.open("a", encoding="utf-8") as output, tempfile.TemporaryFile() as captured:
        separate_group = timeout is not None and os.name == "posix"
        proc = None
        status = "interrompido"
        try:
            proc = await asyncio.create_subprocess_exec(
                *command, stdout=stdout if stdout is not None else captured,
                stderr=captured if stdout is not None else asyncio.subprocess.STDOUT,
                start_new_session=separate_group, env=env,
            )
            code = await asyncio.wait_for(proc.wait(), timeout)
            status = f"falhou (código {code})" if code else "concluído"
        except (asyncio.CancelledError, TimeoutError) as exc:
            if proc is not None:
                try:
                    if separate_group:
                        os.killpg(proc.pid, signal.SIGKILL)
                    else:
                        proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
            if isinstance(exc, TimeoutError):
                status = f"yt-dlp excedeu o prazo de {timeout} s"
                raise DownloadTimeout(f"{status}; consulte {log}") from exc
            status = "cancelado"
            raise
        except OSError as exc:
            status = f"falhou ao executar a ferramenta ({exc})"
            raise
        finally:
            _write_process_log(output, captured, heading, status, time.monotonic() - started)
    if code:
        raise RuntimeError(f"{tool} terminou com código {code}; consulte {log}")


# Preserva os metadados da lista para consultas feitas diretamente por link.
async def read_youtube_playlist(target, log, *, limit=None):
    command = ["yt-dlp", "--ignore-config", "--flat-playlist", "--dump-single-json", "--skip-download"]
    if limit is not None:
        command.extend(["--playlist-end", str(limit)])
    with tempfile.TemporaryFile() as output:
        await process([*command, target], log, stdout=output)
        output.seek(0)
        payload = json.load(output)
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        raise ValueError("formato inesperado na resposta do yt-dlp")
    return payload


async def read_youtube_entries(target, log, *, limit=None):
    playlist = await read_youtube_playlist(target, log, limit=limit)
    return playlist["entries"]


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
        log_message(f"Aviso: não foi possível incorporar a capa: {exc}", role="warning", file=sys.stderr)
    return audio
