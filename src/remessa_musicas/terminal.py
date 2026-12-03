"""Entrada, saída e progresso da interface de terminal."""

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import itertools
import os
import re
import shutil
import sys
import time
from typing import TextIO


_COLORS = {
    "error": "31",
    "warning": "33",
    "success": "32",
    "heading": "1",
    "detail": "2",
    "song": "1;35",
    "url": "36",
    "progress": "35",
}
_URL = re.compile(r"""https?://[^\s<>"']+""", re.IGNORECASE)
_ESCAPES = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[ -/]*[0-~]"
)
_CONTROLS = {code: None for code in (*range(32), *range(127, 160)) if code not in (9, 10)}


class _SongTitle(str):
    """Trecho que representa um título de música."""


@dataclass
class _Animation:
    stream: TextIO
    drawn: bool = False


_animation = ContextVar("_animation", default=None)


# Marca o título para que ele tenha estilo próprio na mensagem.
def song(value):
    return _SongTitle(str(value))


# Remove controles embutidos e mantém os títulos em uma única linha.
def plain_text(part):
    text = _ESCAPES.sub("", str(part))
    if isinstance(part, _SongTitle):
        text = " ".join(text.splitlines()).replace("\t", " ")
    return text.translate(_CONTROLS)


# Encontra os links e mantém a pontuação ao redor no estilo do texto.
def _message_parts(parts, role):
    for part in parts:
        text = plain_text(part)
        color = _COLORS.get("song" if isinstance(part, _SongTitle) else role)
        start = 0
        for match in _URL.finditer(text):
            url = match.group().rstrip(".,;:!?)]}")
            yield color, text[start:match.start()]
            yield _COLORS["url"], url
            start = match.start() + len(url)
        yield color, text[start:]


# Identifica um fluxo conectado a um terminal compatível.
def _terminal_supported(stream):
    return os.environ.get("TERM") != "dumb" and getattr(stream, "isatty", lambda: False)()


# Renderiza a mensagem conforme o suporte a cores do fluxo escolhido.
def render_message(*parts, role=None, file=None) -> str:
    stream = sys.stdout if file is None else file
    if "NO_COLOR" in os.environ or not _terminal_supported(stream):
        return "".join(plain_text(part) for part in parts)

    chunks = ((color, text) for color, text in _message_parts(parts, role) if text)
    output = []
    for color, group in itertools.groupby(chunks, key=lambda chunk: chunk[0]):
        text = "".join(text for _, text in group)
        output.append(f"\033[{color}m{text}\033[0m" if color else text)
    return "".join(output)


# Verifica se duas saídas interativas aparecem no mesmo terminal.
def _same_terminal(left, right):
    if left is right:
        return True
    try:
        return os.ttyname(left.fileno()) == os.ttyname(right.fileno())
    except (AttributeError, OSError, ValueError):
        return False


# Limpa a linha de progresso somente se a mensagem for escrita sobre ela.
def _clear_progress(stream):
    animation = _animation.get()
    if animation is not None and animation.drawn and _same_terminal(stream, animation.stream):
        animation.stream.write("\r\033[2K")
        animation.stream.flush()
        animation.drawn = False


# Escreve uma mensagem e pode separar o início de uma seção.
def print_message(*parts, role=None, section=False, file=None, flush=False):
    stream = sys.stdout if file is None else file
    _clear_progress(stream)
    separator = "\n" if section else ""
    print(separator + render_message(*parts, role=role, file=stream), file=stream, flush=flush)


# Exibe uma pergunta e retorna a resposta digitada.
def prompt_input(*parts):
    _clear_progress(sys.stdout)
    return input(render_message(*parts, file=sys.stdout))


# Escreve e libera imediatamente uma mensagem de acompanhamento.
def log_message(*parts, role=None, section=False, file=None, flush=True):
    print_message(*parts, role=role, section=section, file=file, flush=flush)


# Identifica a faixa antes da mensagem de acompanhamento.
def track_log(name, detail, *, role=None, file=None):
    log_message("[", song(name), "] ", detail, role=role, file=file)


# Indica se a saída de diagnóstico suporta animação de terminal.
def progress_supported():
    return _terminal_supported(sys.stderr)


# Monta uma linha de progresso adaptada à largura e à codificação do terminal.
def loading_line(progress, frame, *, file=None):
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
    stream = sys.stderr if file is None else file
    limit = max(1, width - 1)
    if detail is not None:
        if width < 40:
            return render_message(f"{frame} {ratio:3.0%} | {detail}"[:limit], role="progress", file=stream)
    elif width < 55:
        return render_message(f"{frame} {finished}/{total} | {failed} falhas | {clock}"[:limit], role="progress", file=stream)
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
    return render_message(line[:limit], role="progress", file=stream)


# Atualiza a barra com os resultados reais e o tempo decorrido da remessa.
async def animate_loading(progress, animation):
    progress = progress or {"states": {}, "started": time.monotonic(), "unicode": True}
    frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if progress["unicode"] else "|/-\\"
    for frame in itertools.cycle(frames):
        animation.stream.write("\r\033[2K" + loading_line(progress, frame, file=animation.stream))
        animation.stream.flush()
        animation.drawn = True
        await asyncio.sleep(0.1)


# Anima o progresso no terminal interativo e restaura o cursor ao sair.
@asynccontextmanager
async def loading_indicator(progress=None):
    if not progress_supported():
        yield
        return

    animation = _Animation(sys.stderr)
    token = _animation.set(animation)
    task = asyncio.create_task(animate_loading(progress, animation))
    try:
        animation.stream.write("\033[?25l")
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        animation.drawn = False
        _animation.reset(token)
        animation.stream.write("\033[?25h\r\033[2K")
        animation.stream.flush()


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
