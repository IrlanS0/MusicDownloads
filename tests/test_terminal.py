import asyncio
import io
import os
import re
import tempfile
import unittest
from unittest.mock import patch

from remessa_musicas.cli import main
from remessa_musicas.terminal import loading_indicator, log_message, render_message, song


SGR = re.compile(r"\x1b\[[0-9;]*m")


class TerminalStyleTests(unittest.TestCase):
    # Aplica estilo individualmente a cada saída e preserva o conteúdo quando sem cor.
    def test_cli_album_sections_links_and_errors_respect_output_streams(self):
        name = "Faixa de exemplo"
        url = "https://www.youtube.com/watch?v=Example0001"
        album = "Álbum de exemplo", "https://www.youtube.com/playlist?list=exemplo", [(name, url)]
        cases = (
            ("terminal", True, True, "xterm-256color", False, True, True),
            ("stdout redirecionado", False, True, "xterm-256color", False, False, True),
            ("stderr redirecionado", True, False, "xterm-256color", False, True, False),
            ("ambos redirecionados", False, False, "xterm-256color", False, False, False),
            ("NO_COLOR vazio", True, True, "xterm-256color", True, False, False),
            ("TERM=dumb", True, True, "dumb", False, False, False),
        )
        with tempfile.TemporaryDirectory() as state:
            for label, stdout_tty, stderr_tty, term, no_color, color_out, color_err in cases:
                stdout, stderr = io.StringIO(), io.StringIO()
                with (
                    self.subTest(mode=label),
                    patch.dict(os.environ, {"TERM": term, "XDG_STATE_HOME": state}),
                    patch.object(stdout, "isatty", return_value=stdout_tty),
                    patch.object(stderr, "isatty", return_value=stderr_tty),
                    patch("sys.stdout", stdout),
                    patch("sys.stderr", stderr),
                    patch("remessa_musicas.cli.shutil.which", return_value="/usr/bin/yt-dlp"),
                    patch("remessa_musicas.cli.search_album", return_value=album),
                    patch("builtins.input", side_effect=[album[0], "0", ""]),
                ):
                    os.environ.pop("NO_COLOR", None)
                    if no_color:
                        os.environ["NO_COLOR"] = ""
                    self.assertEqual(main(["find", "album"]), 0)
                    self.assertEqual(main(["find"]), 2)
                    output, errors = stdout.getvalue(), stderr.getvalue()
                    plain = SGR.sub("", output)
                    self.assertIn("\n\nÁlbum encontrado:", plain)
                    self.assertIn(f"{name} — {url}", plain)
                    self.assertIn("Erro: informe o nome da música", SGR.sub("", errors))
                    if color_out:
                        self.assertIn(f"\x1b[1;35m{name}\x1b[0m", output)
                        self.assertIn(f"\x1b[36m{url}\x1b[0m", output)
                    else:
                        self.assertNotIn("\x1b", output)
                    if color_err:
                        self.assertIn("\x1b[31mErro:", errors)
                    else:
                        self.assertNotIn("\x1b", errors)

    # Destaca a faixa e o endereço sem perder a cor da mensagem após cada trecho.
    def test_mixed_error_restores_role_color_after_link(self):
        destination = io.StringIO()
        url = "https://youtu.be/Example0001"
        with (
            patch.dict(os.environ, {"TERM": "xterm-256color"}),
            patch.object(destination, "isatty", return_value=True),
        ):
            os.environ.pop("NO_COLOR", None)
            rendered = render_message("Falha em ", song("Faixa"), ", ", url, " indisponível",
                                      role="error", file=destination)
        self.assertEqual(SGR.sub("", rendered), f"Falha em Faixa, {url} indisponível")
        self.assertIn("\x1b[31mFalha em ", rendered)
        self.assertIn("\x1b[1;35mFaixa", rendered)
        self.assertIn(f"\x1b[36m{url}", rendered)
        self.assertRegex(rendered, rf"{re.escape(url)}(?:\x1b\[0m)?\x1b\[31m indisponível")


class TerminalProgressTests(unittest.IsolatedAsyncioTestCase):
    # Mantém a animação em stderr quando uma mensagem segue para outro fluxo.
    async def test_only_messages_on_the_progress_terminal_clear_its_line(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, {"TERM": "xterm-256color", "NO_COLOR": ""}),
            patch.object(stderr, "isatty", return_value=True),
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
        ):
            async with loading_indicator():
                await asyncio.sleep(0)
                frame = stderr.getvalue()
                self.assertIn("0/0", frame)
                log_message("Saída redirecionada")
                self.assertEqual(stdout.getvalue(), "Saída redirecionada\n")
                self.assertEqual(stderr.getvalue(), frame)
                log_message("Falha", file=stderr, role="error")
                self.assertEqual(stderr.getvalue()[len(frame):], "\r\x1b[2KFalha\n")
