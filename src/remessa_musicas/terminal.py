"""Entrada, saída e progresso da interface de terminal."""

import asyncio
from contextlib import asynccontextmanager
import itertools
import os
import shutil
import sys
import time


# Escreve uma mensagem na saída escolhida e pode liberá-la imediatamente.
def print_message(message, *, file=None, flush=False):
    print(message, file=file, flush=flush)


# Exibe uma pergunta e retorna a resposta digitada.
def prompt_input(prompt):
    return input(prompt)


# Limpa a linha da animação no terminal interativo e escreve a mensagem.
def log_message(message, *, file=None, flush=True):
    if progress_supported():
        sys.stderr.write("\r\033[2K")
        sys.stderr.flush()
    print(message, file=file, flush=flush)


# Indica se a saída de diagnóstico suporta animação de terminal.
def progress_supported():
    return sys.stderr.isatty() and os.environ.get("TERM") != "dumb"


# Monta uma linha de progresso adaptada à largura e à codificação do terminal.
def loading_line(progress, frame):
    states = list(progress["states"].values())
    total = len(states)
    done = states.count("concluido")
    failed = states.count("falhou")
    finished = done + failed
    ratio = finished / total if total else 0
    elapsed = max(0, int(time.monotonic() - progress["started"]))
    clock = f"{elapsed // 60:02d}:{elapsed % 60:02d}"
    width = shutil.get_terminal_size(fallback=(80, 24)).columns
    detail = progress.get("detail")
    if detail is not None:
        if width < 40:
            return f"{frame} {ratio:3.0%} | {detail}"[:max(1, width - 1)]
    elif width < 55:
        return f"{frame} {finished}/{total} | {failed} falhas | {clock}"[:max(1, width - 1)]
    elif width >= 115:
        detail = f"OK {done} | falhas {failed} | download {states.count('download')}/{progress.get('downloads', 5)} | conversão {states.count('conversao')}/{progress.get('conversions', 2)} | fila {states.count('fila')}"
    elif width < 75:
        detail = f"falhas {failed}"
    else:
        detail = f"OK {done} !{failed} D:{states.count('download')}/{progress.get('downloads', 5)} C:{states.count('conversao')}/{progress.get('conversions', 2)}"
    fixed = f"{frame} [] {ratio:3.0%} {finished}/{total} | {detail} | {clock}"
    bar_width = min(24, max(1, width - len(fixed) - 1))
    filled = int(bar_width * ratio)
    bar = "━" * filled + "─" * (bar_width - filled) if progress["unicode"] else "#" * filled + "-" * (bar_width - filled)
    line = f"{frame} [{bar}] {ratio:3.0%} {finished}/{total} | {detail} | {clock}"
    if os.environ.get("NO_COLOR") is None:
        return f"\033[35m{line}\033[0m"
    return line


# Atualiza a barra com os resultados reais e o tempo decorrido da remessa.
async def animate_loading(progress=None):
    progress = progress or {"states": {}, "started": time.monotonic(), "unicode": True}
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if progress["unicode"] else "|/-\\"
    for frame in itertools.cycle(frames):
        sys.stderr.write("\r\033[2K" + loading_line(progress, frame))
        sys.stderr.flush()
        await asyncio.sleep(0.1)


# Anima o progresso no terminal interativo e restaura o cursor ao sair.
@asynccontextmanager
async def loading_indicator(progress=None):
    animation = asyncio.create_task(animate_loading(progress)) if progress_supported() else None
    if animation is not None:
        sys.stderr.write("\033[?25l")
    try:
        yield
    finally:
        if animation is not None:
            animation.cancel()
            await asyncio.gather(animation, return_exceptions=True)
            sys.stderr.write("\033[?25h\r\033[2K")
            sys.stderr.flush()


# Inicializa a barra com a fila, os detalhes da operação e a codificação do terminal.
def create_progress(keys, **details):
    encoding = getattr(sys.stderr, "encoding", None) or "utf-8"
    try:
        "⠋━".encode(encoding)
        unicode_output = True
    except (UnicodeEncodeError, LookupError):
        unicode_output = False
    return {"states": dict.fromkeys(keys, "fila"), "started": time.monotonic(),
            "unicode": unicode_output, **details}
