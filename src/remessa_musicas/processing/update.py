"""Acompanhamento das etapas do atualizador no terminal."""

import asyncio
import os
import signal
import sys

from ..terminal import create_progress, loading_indicator, loading_line, print_message


# Acompanha as etapas do Git e do pipx com a barra de progresso do aplicativo.
async def run_update_with_progress(command):
    progress = create_progress(("git", "pipx"), detail="Git")
    posix = os.name == "posix"
    output = []
    async with loading_indicator(progress):
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, "MUSICS_UPDATE_PROGRESS": "1"}, start_new_session=posix,
        )
        try:
            async for line in process.stdout:
                if line == b"musics-update:git\n":
                    progress["states"]["git"] = "concluido"
                    progress["detail"] = "pipx"
                else:
                    output.append(line)
            code = await process.wait()
        except asyncio.CancelledError:
            try:
                if posix:
                    os.killpg(process.pid, signal.SIGINT)
                else:
                    process.terminate()
            except ProcessLookupError:
                pass
            await process.communicate()
            raise
    if code == 0:
        progress["states"].update(git="concluido", pipx="concluido")
        progress["detail"] = "Atualizado"
        print_message(loading_line(progress, "✓" if progress["unicode"] else "+"), file=sys.stderr)
    if output:
        stream = sys.stdout if code == 0 else sys.stderr
        stream.write(b"".join(output).decode(stream.encoding or "utf-8", errors="replace"))
        stream.flush()
    return code
