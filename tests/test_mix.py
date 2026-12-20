import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import wave

from remessa_musicas.cli import main
from remessa_musicas.processing import media
from remessa_musicas.tracks.manifest import read_song_list
from remessa_musicas.tracks.mix import parse_mix_url


PLAYLIST = "https://www.youtube.com/playlist?list=PLminhaLista"
RADIO = "https://www.youtube.com/watch?v=Primeira001&list=RDPrimeira001"
TRACKS = [{"id": "Primeira001", "title": "Abertura"}, {"id": "Segunda0001", "title": "Final"}]


class MixTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}))
        self.enterContext(patch("pathlib.Path.cwd", return_value=self.root))
        self.stdout = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.stderr = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.enterContext(patch("shutil.which", return_value="/usr/bin/yt-dlp"))
        self.check = self.enterContext(patch.object(media, "check_tools", return_value=True))

    def test_search_and_download_selected_playlist(self):
        results = [
            None,
            {"title": "Inválida", "url": "https://example.org/playlist?list=PL1"},
            {"title": "Outra", "url": PLAYLIST, "channel": "Banda"},
            {"title": "Repetida", "url": PLAYLIST},
            {"title": "Rádio", "url": RADIO},
        ]

        async def lookup(command, log, *, stdout):
            self.assertIn("--flat-playlist", command)
            self.assertIn("--skip-download", command)
            limit = command[command.index("--playlist-end") + 1]
            target = urlsplit(command[-1])
            if target.path == "/results":
                self.assertEqual(limit, "15")
                self.assertEqual(parse_qs(target.query), {"search_query": ["Forró & MPB"], "sp": ["EgIQAw=="]})
                data = {"entries": results}
            else:
                self.assertEqual(command[-1], RADIO)
                self.assertEqual(limit, "25")
                data = {"entries": TRACKS}
            stdout.write(json.dumps(data).encode())

        with (
            patch.object(media, "process", side_effect=lookup) as process,
            patch("builtins.input", side_effect=["Forró & MPB", "3", "2", "1"]),
            patch("remessa_musicas.cli.execute_batch", return_value=True) as download,
        ):
            self.assertEqual(main(["find", "mix", "-de", str(self.root), "-dl", "3", "-c", "1"]), 0)
        self.assertEqual(process.await_count, 2)
        output = self.stdout.getvalue()
        self.assertIn("Outra — Banda", output)
        self.assertNotIn("Repetida", output)
        self.assertNotIn("Inválida", output)
        self.assertIn("Digite um número entre 0 e 2", output)
        self.assertLess(output.index("Abertura"), output.index("Final"))
        [(manifest, destination, logs)] = download.call_args.args[0]
        self.assertEqual(destination, self.root)
        self.assertEqual(logs.parent.name, "find-mix")
        self.assertEqual(manifest["albums"], ["Rádio"])
        self.assertEqual(manifest["format"], "mp3")
        self.assertTrue(manifest["_auto_names"])
        self.assertEqual((manifest["config"]["downloads"], manifest["config"]["conversions"]), (3, 1))
        self.assertEqual([s["url"] for s in manifest["songs"]],
                         [f"https://www.youtube.com/watch?v={t['id']}" for t in TRACKS])

    def test_direct_link_exports_only_previewed_tracks(self):
        entries = [TRACKS[0], None, TRACKS[0], {"id": "privado0001", "title": "[Private video]"},
                   {"id": "AoVivo00001", "title": "Agora", "live_status": "is_live"},
                   {"id": "invalido", "title": "Sem ID"}, {"id": "Segunda0001", "title": "Abertura"},
                   {"id": "Terceira001", "title": "Além do limite"}]
        existing = self.root / "Dia _ Noite_mix.csv"
        existing.write_text("original")
        with (
            patch.object(media, "read_youtube_playlist", return_value={"title": "Dia / Noite", "entries": entries}) as read,
            patch("builtins.input", side_effect=["2"]),
        ):
            self.assertEqual(main(["find", "mix", "https://youtu.be/Primeira001?list=RDPrimeira001&si=abc",
                                   "--limit", "7"]), 0)
        read.assert_awaited_once()
        self.assertEqual(read.call_args.args[0], RADIO)
        self.assertEqual(read.call_args.kwargs["limit"], 7)
        self.assertEqual(existing.read_text(), "original")
        songs = read_song_list(self.root / "Dia _ Noite_mix-2.csv")["songs"]
        self.assertEqual([s["name"] for s in songs], ["Abertura", "Abertura (2)"])
        self.assertEqual([s["url"] for s in songs], [f"https://www.youtube.com/watch?v={t['id']}" for t in TRACKS])
        output = self.stdout.getvalue()
        for excluded in ("Além do limite", "Agora", "[Private video]", "Sem ID"):
            self.assertNotIn(excluded, output)
        self.assertEqual(output.count("Abertura"), 2)
        self.check.assert_not_called()

    def test_link_formats(self):
        self.assertEqual(parse_mix_url(RADIO.replace("www.", "music.") + "&index=2").url, RADIO)
        self.assertEqual(parse_mix_url("https://youtube.com/playlist?list=RDPrimeira001").url, RADIO)
        self.assertEqual(parse_mix_url("https://m.youtube.com/watch?v=Segunda0001&list=PLminhaLista").url, PLAYLIST)
        self.assertIsNone(parse_mix_url(PLAYLIST).track_limit(None))

    def test_invalid_inputs_do_not_start_lookup(self):
        with patch.object(media, "process") as process:
            for args in ([""], ["http://youtube.com/playlist?list=PL1"], ["https://youtu.be/Primeira001"],
                         [PLAYLIST + "%26x"], [PLAYLIST + "&list=PL2"], ["https://youtube.com.evil/playlist?list=PL1"],
                         [RADIO, "--limit", "0"], [RADIO, "--limit", "-1"]):
                with self.subTest(args=args):
                    self.assertEqual(main(["find", "mix", *args]), 2)
            process.assert_not_called()

    def test_cancel_empty_and_failed_lookup(self):
        cases = [
            ("Busca", {"entries": [{"title": "Opção", "url": PLAYLIST}]}, ["0"], 0),
            ("Busca", {"entries": []}, [], 1),
            (PLAYLIST, {"entries": []}, [], 1),
            (PLAYLIST, {"entries": TRACKS}, [""], 0),
            (RADIO, RuntimeError("falha simulada"), [], 1),
        ]
        for query, result, answers, code in cases:
            with (
                self.subTest(query=query, result=result),
                patch.object(media, "read_youtube_playlist", side_effect=[result]) as read,
                patch("builtins.input", side_effect=answers),
            ):
                self.assertEqual(main(["find", "mix", query]), code)
                read.assert_awaited_once()
        self.assertIn("falha simulada", self.stderr.getvalue())
        self.check.assert_not_called()
        self.assertEqual(list(self.root.glob("*.csv")), [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg necessário")
    def test_converts_each_track_and_reuses_history(self):
        # Simula apenas o YouTube. A conversão, numeração e gravação são reais.
        process = media.process
        downloads = []

        async def local_media(command, log, *, stdout=None):
            if command[0] != "yt-dlp":
                return await process(command, log, stdout=stdout)
            if "--flat-playlist" in command:
                stdout.write(json.dumps({"title": "Seleção", "entries": TRACKS}).encode())
                return
            self.assertIn("--no-playlist", command)
            self.assertNotIn("list=", command[-1])
            folder = Path(command[command.index("-o") + 1]).parent
            if "--skip-download" in command:
                (folder / "metadata.info.json").write_text('{"artist":"Banda"}')
                return
            downloads.append(command[-1])
            with wave.open(str(folder / "audio.wav"), "wb") as audio:
                audio.setparams((1, 2, 44100, 0, "NONE", "NONE"))
                audio.writeframes(bytes(8820))

        with patch.object(media, "process", side_effect=local_media), patch("builtins.input", return_value="1"):
            for _ in range(2):
                self.assertEqual(main(["find", "mix", PLAYLIST, "-de", str(self.root)]), 0)
        self.assertEqual(len(downloads), 2)
        files = sorted((self.root / "Seleção").glob("*.mp3"))
        self.assertEqual([f.name for f in files], ["1 - Abertura - Banda.mp3", "2 - Final - Banda.mp3"])
        self.assertTrue(all(f.stat().st_size for f in files))
