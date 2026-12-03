import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from remessa_musicas.cli import main
from remessa_musicas.tracks.manifest import read_song_list


class AlbumSearchTests(unittest.TestCase):
    # Isola os arquivos e a saída do comando sem exigir binários instalados.
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.directory / "state")}))
        self.stdout = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.stderr = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.enterContext(patch("pathlib.Path.cwd", return_value=self.directory))
        self.enterContext(patch("shutil.which", side_effect={"yt-dlp": "/usr/bin/yt-dlp"}.get))
        self.download = self.enterContext(patch("remessa_musicas.cli.execute_batch"))

    # Prefere a playlist oficial e apresenta os vídeos na ordem do álbum.
    def test_lists_official_album_tracks_in_order(self):
        playlist_id = "OLAK5uy_albumOficial1234567890"
        playlist = f"https://www.youtube.com/playlist?list={playlist_id}"
        other_id = "PLlistaAlternativa1234567890"
        results = [
            {"id": other_id, "url": f"https://www.youtube.com/playlist?list={other_id}",
             "title": "2 É Demais", "ie_key": "YoutubeTab"},
            {"id": playlist_id, "url": playlist, "title": "2 É Demais", "ie_key": "YoutubeTab"},
        ]
        tracks = [
            {"id": "Segunda0001", "title": "Segunda canção", "ie_key": "Youtube"},
            None,
            {"id": "Privado0001", "title": "[Private video]", "ie_key": "Youtube"},
            {"id": "Primeira001", "title": "Primeira canção", "ie_key": "Youtube"},
        ]

        # Simula a busca por playlists e a leitura das faixas com metadados.
        async def process_album(command, log, *, stdout):
            self.assertEqual(command[0], "yt-dlp")
            for option in ("--flat-playlist", "--dump-single-json", "--skip-download"):
                self.assertIn(option, command)
            target = urlsplit(command[-1])
            if target.path == "/results":
                self.assertEqual((target.scheme, target.netloc), ("https", "www.youtube.com"))
                self.assertEqual(parse_qs(target.query), {"search_query": ["2 é Demais"], "sp": ["EgIQAw=="]})
                self.assertEqual(command[command.index("--playlist-end") + 1], "15")
                payload = {"entries": results}
            else:
                self.assertEqual(command[-1], playlist)
                payload = {"title": "2 É Demais", "entries": tracks}
            stdout.write(json.dumps(payload).encode())

        with (
            patch("remessa_musicas.processing.media.process", side_effect=process_album) as process,
            patch("builtins.input", side_effect=["2 é Demais", ""]) as prompt,
        ):
            self.assertEqual(main(["find", "album"]), 0)

        self.assertEqual(prompt.call_count, 2)
        self.assertEqual(process.await_count, 2)
        log = self.directory / "state" / "musicdownloads" / "find-album" / "busca.log"
        self.assertEqual([call.args[1] for call in process.await_args_list], [log, log])
        self.assertFalse((self.directory / "downloads").exists())
        self.download.assert_not_called()
        self.assertEqual(list(self.directory.rglob("*.csv")), [])
        output = self.stdout.getvalue()
        self.assertIn("2 É Demais", output)
        self.assertIn("Segunda canção", output)
        self.assertIn("Primeira canção", output)
        self.assertNotIn("https://www.youtube.com/watch?v=Privado0001", output)
        self.assertLess(
            output.index("https://www.youtube.com/watch?v=Segunda0001"),
            output.index("https://www.youtube.com/watch?v=Primeira001"),
        )

    # Usa o artista informado para distinguir álbuns de mesmo nome.
    def test_prefers_the_requested_artist(self):
        playlist_id = "OLAK5uy_artistaCerto1234567890"
        playlist = f"https://www.youtube.com/playlist?list={playlist_id}"
        other_id = "OLAK5uy_outraBanda1234567890"
        results = [
            {"id": other_id, "url": f"https://www.youtube.com/playlist?list={other_id}",
             "title": "2 É Demais", "channel": "Outra Banda - Topic", "ie_key": "YoutubeTab"},
            {"id": playlist_id, "url": playlist,
             "title": "2 É Demais", "channel": "Grupo Naquele Pique - Topic", "ie_key": "YoutubeTab"},
        ]

        # Devolve dois álbuns homônimos e aceita apenas a playlist do artista pedido.
        async def process_album(command, log, *, stdout):
            if urlsplit(command[-1]).path == "/results":
                payload = {"entries": results}
            else:
                self.assertEqual(command[-1], playlist)
                payload = {"title": "2 É Demais", "entries": [
                    {"id": "FaixaCerta1", "title": "Faixa do artista", "ie_key": "Youtube"}
                ]}
            stdout.write(json.dumps(payload).encode())

        with (
            patch("remessa_musicas.processing.media.process", side_effect=process_album),
            patch("builtins.input", side_effect=["Grupo Naquele Pique - 2 é Demais", "0"]),
        ):
            self.assertEqual(main(["find", "album"]), 0)
        self.assertIn("https://www.youtube.com/watch?v=FaixaCerta1", self.stdout.getvalue())

    # Encaminha as faixas ordenadas ao pipeline com limites definidos sem perguntas extras.
    def test_downloads_album_with_requested_settings(self):
        title = "2 É Demais"
        destination = self.directory / "Músicas"
        links = ["https://www.youtube.com/watch?v=Segunda0001", "https://www.youtube.com/watch?v=Primeira001"]
        album = title, "https://www.youtube.com/playlist?list=OLAK5uy_album1234", [("Canção", url) for url in links]
        for flags, expected in (([], (5, 2)), (["-dl", "3", "-c", "1"], (3, 1))):
            self.download.reset_mock()
            with (
                self.subTest(flags=flags),
                patch("remessa_musicas.cli.search_album", return_value=album),
                patch("remessa_musicas.processing.media.check_tools", return_value=True),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=[title, "3", "1"]) as prompts,
            ):
                self.assertEqual(main(["find", "album", "-de", str(destination), *flags]), 0)
                self.assertEqual(prompts.call_count, 3)
                self.download.assert_awaited_once()
                [(manifest, actual_destination, _)] = self.download.call_args.args[0]
                self.assertEqual(actual_destination, destination)
                self.assertEqual(manifest["albums"], [title])
                self.assertEqual([song["url"] for song in manifest["songs"]], links)
                self.assertEqual([song["name"] for song in manifest["songs"]], ["Canção", "Canção (2)"])
                self.assertTrue(manifest["_auto_names"])
                self.assertEqual((manifest["config"]["downloads"], manifest["config"]["conversions"]), expected)
        self.assertIn("Escolha 1, 2 ou 0.", self.stdout.getvalue())
        self.assertEqual(list(self.directory.glob("*.csv")), [])

    # Grava os links em um CSV importável sem baixar faixas ou substituir um arquivo anterior.
    def test_saves_reusable_csv_without_overwriting(self):
        title = "2 É Demais / Ao Vivo"
        album_name = "2 É Demais _ Ao Vivo"
        links = ["https://www.youtube.com/watch?v=Segunda0001", "https://www.youtube.com/watch?v=Primeira001"]
        album = title, "https://www.youtube.com/playlist?list=OLAK5uy_album1234", list(zip(["Ao vivo", "Estúdio"], links))
        original = self.directory / f"{album_name}_album.csv"
        original.write_text("arquivo existente", encoding="utf-8")
        with (
            patch("remessa_musicas.cli.search_album", return_value=album),
            patch("remessa_musicas.processing.media.check_tools") as check_tools,
            patch("builtins.input", side_effect=[title, "2"]),
        ):
            self.assertEqual(main(["find", "album"]), 0)

        path = self.directory / f"{album_name}_album-2.csv"
        self.assertEqual(original.read_text(encoding="utf-8"), "arquivo existente")
        manifest = read_song_list(path)
        self.assertEqual(manifest["albums"], [album_name])
        self.assertEqual([song["url"] for song in manifest["songs"]], links)
        self.assertEqual([song["name"] for song in manifest["songs"]], ["Ao vivo", "Estúdio"])
        self.assertIn(str(path), self.stdout.getvalue())
        self.download.assert_not_called()
        check_tools.assert_not_called()

    # Encerra com erro quando a consulta não devolve playlists.
    def test_reports_no_album_match(self):
        # Representa uma busca concluída sem resultados.
        async def empty_search(command, log, *, stdout):
            stdout.write(b'{"entries": []}')

        with (
            patch("remessa_musicas.processing.media.process", side_effect=empty_search) as process,
            patch("builtins.input", return_value="Álbum ausente"),
        ):
            self.assertEqual(main(["find", "album"]), 1)
        self.assertIn("Nenhum álbum encontrado", self.stdout.getvalue())
        process.assert_awaited_once()
        self.download.assert_not_called()

    # Informa a falha da ferramenta externa e encerra o comando.
    def test_reports_external_search_failure(self):
        with (
            patch("remessa_musicas.processing.media.process",
                  side_effect=RuntimeError("falha simulada no yt-dlp")) as process,
            patch("builtins.input", return_value="2 é Demais"),
        ):
            self.assertEqual(main(["find", "album"]), 1)
        self.assertIn("falha simulada no yt-dlp", self.stderr.getvalue())
        process.assert_awaited_once()
        self.download.assert_not_called()
