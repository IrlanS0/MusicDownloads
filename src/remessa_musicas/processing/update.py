"""Acompanhamento das etapas do atualizador no terminal."""

import asyncio
import io
import os
import signal
import sys
import tempfile

from ..terminal import create_progress, loading_indicator, loading_line, print_message, render_message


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
