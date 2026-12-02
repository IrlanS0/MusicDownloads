import asyncio
import csv
import errno
import io
import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import ANY, patch

from remessa_musicas.cli import build_parser, build_add_parser, main, music_directory, choose_concurrency
from remessa_musicas.tracks.manifest import manifest_from_rows, read_manifest, read_song_list, song_key
from remessa_musicas.processing.pipeline import execute, run_song
from remessa_musicas.processing.state import assign_indexes, prune_sessions, retry_entry
from remessa_musicas.processing.media import DownloadTimeout, attach_cover, process
from remessa_musicas.tracks.metadata import track_names
from remessa_musicas.tracks.search import search_songs
from remessa_musicas.terminal import loading_indicator, loading_line


class CommandTests(unittest.TestCase):
    # Importa nome de arquivo com número e vírgulas e envia só o título e o artista à busca.
    def test_find_accepts_copied_filenames_in_list_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "lista.csv"
            source.write_text("nome\n'2 - Galos, noites e quintais - Belchior.mp3'\n"
                              "'3 - Na hora do almoço (Áudio Oficial) - Belchior.mp3'\n", encoding="utf-8")
            expected = {
                "Galos, noites e quintais - Belchior": ("Galos, noites e quintais", "Galos000001"),
                "Na hora do almoço - Belchior": ("Na hora do almoço", "Almoco00001"),
            }
            queries = []

            # Registra a consulta limpa e devolve o vídeo esperado para cada faixa.
            async def simulate_search(command, log, *, stdout):
                query = command[-1].split(":", 1)[1]
                queries.append(query)
                title, video_id = expected[query]
                entries = [{"id": video_id, "title": title, "channel": "Belchior - Topic"}]
                stdout.write(json.dumps({"entries": entries}).encode())

            with patch("pathlib.Path.cwd", return_value=root), \
                 patch("remessa_musicas.processing.media.shutil.which", return_value="/usr/bin/yt-dlp"), \
                 patch("remessa_musicas.processing.media.process", simulate_search), \
                 patch("builtins.input", return_value="n"):
                self.assertEqual(main(["find", "-f", str(source), "-dl", "1"]), 0)
            self.assertEqual(queries, list(expected))
            with (root / "lista_find.csv").open(encoding="utf-8", newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([row["titulo_encontrado"] for row in rows], [title for title, _ in expected.values()])
            self.assertEqual(track_names({"title": "Galos, noites e quintais - Belchior", "channel": "Belchior - Topic"}, ""),
                             ("Galos, noites e quintais", "Belchior"))
            self.assertEqual(track_names({}, "'3 - Na hora do almoço (Áudio Oficial) - Belchior.mp3'"),
                             ("Na hora do almoço", "Belchior"))

    # Confere que a escolha manual vai para o CSV e para a fila, e que pular exclui a faixa da importação.
    def test_find_review_chooses_alternative_and_skips_track(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "escolhas.txt"
            source.write_text("Canção\nOutra faixa\n", encoding="utf-8")

            # Simula versões ao vivo e de estúdio com números de visualizações diferentes.
            async def simulate_search(command, log, *, stdout):
                name = command[-1].split(":", 1)[1]
                entries = [
                    {"id": "MoreViews01", "title": f"{name} (Ao vivo)", "view_count": 1000},
                    {"id": "StudioVer01", "title": f"{name} (Estúdio)", "channel": "Banda", "duration": 192, "view_count": 200},
                ]
                stdout.write(json.dumps({"entries": entries}).encode())

            with patch("pathlib.Path.cwd", return_value=root), patch("sys.stdin.isatty", return_value=False), \
                 patch("remessa_musicas.processing.media.shutil.which", return_value="/usr/bin/yt-dlp"), \
                 patch("remessa_musicas.processing.media.process", simulate_search), \
                 patch("remessa_musicas.processing.media.check_tools", return_value=True), \
                 patch("remessa_musicas.cli.execute_batch", return_value=True) as download, \
                 patch("sys.stdout", new_callable=io.StringIO) as output, \
                 patch("builtins.input", side_effect=["9", "2", "0", ""]):
                self.assertEqual(main(["find", "--review", "-f", str(source), "-de", str(root)]), 0)

            video = "https://www.youtube.com/watch?v=StudioVer01"
            self.assertIn(video, output.getvalue())
            self.assertIn("3:12", output.getvalue())
            self.assertIn("Digite um número entre 0 e 2.", output.getvalue())
            result = root / "escolhas_find.csv"
            with result.open(encoding="utf-8", newline="") as file:
                chosen, skipped = csv.DictReader(file)
            self.assertEqual((chosen["url"], chosen["titulo_encontrado"]), (video, "Canção (Estúdio)"))
            self.assertEqual((skipped["url"], skipped["status"]), ("", "pulada"))
            [(manifest, _, _)] = download.call_args.args[0]
            self.assertEqual([song["url"] for song in manifest["songs"]], [video])
            self.assertEqual([song["url"] for song in read_song_list(result)["songs"]], [video])

    # Exibe candidatos para cada faixa mesmo quando o título e o artista não passam no filtro automático.
    def test_find_review_offers_up_to_15_candidates_per_track(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "lista.txt"
            source.write_text("Artista - Primeira faixa\nBanda - Segunda faixa\n", encoding="utf-8")

            # Oferece resultados suficientes para testar o limite, as duplicatas e a exclusão de transmissões.
            async def simulate_search(command, log, *, stdout):
                prefix, query = command[-1].split(":", 1)
                self.assertEqual(prefix, "ytsearch15")
                label = "A" if query.startswith("Artista") else "B"
                entries = [
                    {"id": f"{label}{index:010d}", "title": f"Gravação {label} {index}"}
                    for index in range(1, 17)
                ]
                entries.insert(0, {"id": "LiveVideo01", "title": "Transmissão", "live_status": "is_live"})
                entries.insert(2, entries[1])
                stdout.write(json.dumps({"entries": entries}).encode())

            with patch("pathlib.Path.cwd", return_value=root), patch("sys.stdin.isatty", return_value=False), \
                 patch("remessa_musicas.processing.media.shutil.which", return_value="/usr/bin/yt-dlp"), \
                 patch("remessa_musicas.processing.media.process", simulate_search), \
                 patch("sys.stdout", new_callable=io.StringIO) as output, \
                 patch("builtins.input", side_effect=["15", "15", "n"]):
                self.assertEqual(main(["find", "-f", str(source), "--review"]), 0)

            lines = output.getvalue()
            for label in ("A", "B"):
                self.assertIn(f"15. Gravação {label} 15", lines)
                self.assertNotIn(f"Gravação {label} 16", lines)
            self.assertNotIn("Transmissão", lines)
            with (root / "lista_find.csv").open(encoding="utf-8", newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([row["url"] for row in rows], [
                "https://www.youtube.com/watch?v=A0000000015",
                "https://www.youtube.com/watch?v=B0000000015",
            ])

    # Verifica o ranking, os álbuns do CSV e o limite padrão sem perguntas de concorrência.
    def test_find_batch_writes_csv_and_downloads_found_tracks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "minhas.csv"
            source.write_text("nome,album\nBanda - Cancao Azul,Para o carro\nBanda - Canção Verde,\nFaixa ausente,Outro álbum\n", encoding="utf-8")
            output = root / "minhas_find.csv"

            # Simula resultados com artistas, títulos e popularidades diferentes para testar a ordem.
            async def simulate_search(command, log, *, stdout):
                entries = [
                    {"id": "Another0001", "title": "Outra - Canção Azul", "view_count": 90_000},
                    {"id": "Smaller0001", "title": "Banda - Canção Azul", "view_count": 120},
                    {"id": "MoreViews01", "title": "Banda - Canção Azul (Clipe Oficial)", "view_count": 1_000},
                    {"id": "Unrelated01", "title": "Banda - Canção Verde", "view_count": 100_000},
                ]
                stdout.write(json.dumps({"entries": entries}).encode("utf-8"))

            with patch("pathlib.Path.cwd", return_value=root), patch("sys.stdin.isatty", return_value=True), \
                 patch("remessa_musicas.processing.media.shutil.which", return_value="/usr/bin/yt-dlp"), \
                 patch("remessa_musicas.processing.media.process", simulate_search), \
                 patch("remessa_musicas.cli.search_songs", wraps=search_songs) as search, \
                 patch("remessa_musicas.processing.media.check_tools", return_value=True), \
                 patch("remessa_musicas.cli.execute_batch", return_value=True) as download, \
                 patch("builtins.input", side_effect=[""]) as prompts:
                self.assertEqual(main(["find", "-f", str(source), "-de", str(root)]), 0)
            prompts.assert_called_once_with("Baixar 2 faixa(s) encontrada(s)? [S/n] ")
            search.assert_awaited_once_with(["Banda - Cancao Azul", "Banda - Canção Verde", "Faixa ausente"], ANY, 5, review=False)
            with output.open(encoding="utf-8", newline="") as file:
                found, fallback, missing = csv.DictReader(file)
            self.assertEqual(found["url"], "https://www.youtube.com/watch?v=MoreViews01")
            self.assertEqual(found["album"], "Para o carro")
            self.assertEqual(fallback["album"], "minhas")
            self.assertEqual(missing["nome"], "Faixa ausente")
            self.assertEqual(missing["album"], "Outro álbum")
            self.assertEqual(missing["url"], "")
            [(manifest, destination, _)] = download.call_args.args[0]
            self.assertEqual(destination, root)
            self.assertEqual((manifest["config"]["downloads"], manifest["config"]["conversions"]), (5, 2))
            self.assertEqual([(song["album"], song["url"]) for song in manifest["songs"]],
                             [("Para o carro", found["url"]), ("minhas", fallback["url"])])
            self.assertEqual(read_song_list(output, allow_invalid_links=True)["songs"][0]["url"], found["url"])

    # Aplica a flag de downloads tanto à busca por arquivo quanto à remessa encontrada.
    def test_find_batch_applies_concurrency_flags(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "lista.txt"
            source.write_text("Canção\nOutra faixa\n", encoding="utf-8")
            rows = [
                {"nome": "Canção", "url": "https://youtu.be/MoreViews01"},
                {"nome": "Outra faixa", "url": "", "status": "não encontrada"},
            ]
            with (
                patch("pathlib.Path.cwd", return_value=root),
                patch("sys.stdin.isatty", return_value=True),
                patch("remessa_musicas.processing.media.shutil.which", return_value="/usr/bin/yt-dlp"),
                patch("remessa_musicas.cli.search_songs", return_value=rows) as search,
                patch("remessa_musicas.processing.media.check_tools", return_value=True),
                patch("remessa_musicas.cli.execute_batch", return_value=True) as download,
                patch("builtins.input", side_effect=["s"]) as prompts,
            ):
                self.assertEqual(main(["find", "-f", str(source), "-de", str(root), "-dl", "8", "-c", "3"]), 0)
            prompts.assert_called_once_with("Baixar 1 faixa(s) encontrada(s)? [S/n] ")
            search.assert_awaited_once_with(["Canção", "Outra faixa"], ANY, 8, review=False)
            [(manifest, _, _)] = download.call_args.args[0]
            self.assertEqual((manifest["config"]["downloads"], manifest["config"]["conversions"]), (8, 3))

    # Confere que a busca avulsa pede o álbum somente se o download for aceito.
    def test_find_single_decline_or_accept(self):
        with tempfile.TemporaryDirectory() as temp:
            rows = [{"nome": "Canção", "url": "https://youtu.be/MoreViews01"}]
            with patch("pathlib.Path.cwd", return_value=Path(temp)), patch("sys.stdin.isatty", return_value=False), \
                 patch("remessa_musicas.processing.media.shutil.which", return_value="/usr/bin/yt-dlp"), \
                 patch("remessa_musicas.cli.search_songs", return_value=rows), \
                 patch("remessa_musicas.processing.media.check_tools", return_value=True), \
                 patch("remessa_musicas.cli.execute_batch", return_value=True) as download:
                with patch("builtins.input", side_effect=["Canção", "n"]):
                    self.assertEqual(main(["find"]), 0)
                download.assert_not_called()
                with patch("builtins.input", side_effect=["Canção", "", "Meu álbum"]):
                    self.assertEqual(main(["find"]), 0)
                [(manifest, _, _)] = download.call_args.args[0]
                self.assertEqual(manifest["albums"], ["Meu álbum"])

    # Verifica add por arquivo, retorno da faixa sem título e nome manual na retomada.
    def test_metadata_lookup_and_manual_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "lista.csv"
            source.write_text("album,url\nMinha pasta,https://youtu.be/Missing0001\nMinha pasta,https://youtu.be/Known000001\n", encoding="utf-8")
            destination = root / "musicas"
            lookups = []
            cover_commands = []

            # Simula a consulta de metadados, o download e a conversão com capa.
            async def fake_process(command, log):
                if "--write-info-json" in command:
                    lookups.append(command[-1])
                    if command[-1].endswith("/Missing0001"):
                        raise RuntimeError("metadados indisponíveis")
                    folder = Path(command[command.index("-o") + 1]).parent
                    (folder / "metadata.info.json").write_text(json.dumps({
                        "title": "Banda - Canção (feat. Convidada) (Ao vivo) [Official Video]",
                        "track": "Canção", "artist": "Banda",
                    }))
                    (folder / "metadata.webp").write_bytes(b"cover")
                elif command[0] == "yt-dlp":
                    selected = command[command.index("-o") + 1].replace("%(ext)s", "m4a")
                    Path(selected).write_bytes(b"audio")
                else:
                    if "attached_pic" in command:
                        cover_commands.append(command)
                    Path(command[-1]).write_bytes(b"mp3")

            with patch("pathlib.Path.cwd", return_value=root), patch("remessa_musicas.processing.media.check_tools", return_value=True), patch("remessa_musicas.processing.media.process", fake_process), patch("sys.stdin.isatty", return_value=False):
                self.assertEqual(main(["add", "-f", str(source), "-de", str(destination), "-y"]), 1)
                saved = root / "downloads" / "retomada.json"
                [pending] = json.loads(saved.read_text())["items"]
                self.assertEqual((pending["name"], pending["index"]), ("", 1))
                self.assertTrue((destination / "Minha pasta" / "2 - Canção (Ao vivo) - Banda feat. Convidada.mp3").exists())
                self.assertEqual(len(cover_commands), 1)
                with patch("builtins.input", side_effect=["s", "Meu título"]):
                    self.assertEqual(main(["-r", "-f"]), 0)
                self.assertEqual(json.loads(saved.read_text())["items"], [])
                self.assertTrue((destination / "Minha pasta" / "1 - Meu título - Artista desconhecido.mp3").exists())
                self.assertEqual(lookups.count("https://youtu.be/Missing0001"), 2)
                self.assertEqual(main(["add", "-f", str(source), "-de", str(destination), "-y"]), 0)

    # Exclui somente os áudios pedidos e respeita o cancelamento interativo.
    def test_remove_single_and_cancel(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            album = root / "Álbum"
            album.mkdir()
            audio = album / "Faixa.mp3"
            audio.write_bytes(b"audio")
            (album / "Faixa.txt").write_text("conservar")
            (album / "Outra.mp3").write_bytes(b"outra")
            with patch("builtins.input", side_effect=["Álbum", "Faixa", "n"]), patch("remessa_musicas.processing.media.check_tools") as tools:
                self.assertEqual(main(["rm", "-de", temp]), 0)
                self.assertTrue(audio.exists())
                tools.assert_not_called()
            with patch("builtins.input", side_effect=["Álbum", "Faixa", "s"]):
                self.assertEqual(main(["rm", "-de", temp]), 0)
            self.assertFalse(audio.exists())
            self.assertTrue((album / "Faixa.txt").exists())
            self.assertTrue((album / "Outra.mp3").exists())

    # Remove listas com ou sem URL e rejeita caminhos que escapem da biblioteca.
    def test_remove_files_and_unsafe_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            base = root / "audio"
            (base / "Álbum").mkdir(parents=True)
            for extension, content in (("csv", "album,nome\nÁlbum,Faixa\nÁlbum,Faixa\n"), ("txt", "Álbum | Faixa | https://youtu.be/ignored\n"), ("yaml", "albuns:\n- nome: Álbum\n  musicas:\n  - nome: Faixa\n")):
                path = root / f"lista.{extension}"
                path.write_text(content, encoding="utf-8")
                audio = base / "Álbum" / "Faixa.mp3"
                audio.write_bytes(b"audio")
                self.assertEqual(main(["rm", "-f", str(path), "-de", str(base), "-y"]), 0)
                self.assertFalse(audio.exists())
            outside = root / "fora"
            outside.mkdir()
            (outside / "Faixa.mp3").write_bytes(b"preservar")
            (base / "Atalho").symlink_to(outside, target_is_directory=True)
            for album in ("../fora", "Atalho"):
                with patch("builtins.input", side_effect=[album, "Faixa"]), patch("sys.stderr", new_callable=io.StringIO):
                    self.assertEqual(main(["rm", "-de", str(base), "-y"]), 2)
            self.assertTrue((outside / "Faixa.mp3").exists())

    # Exercita histórico antigo, equivalência de links e seleção de versões.
    def test_remove_list_resolves_downloaded_names_without_deleting_other_versions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            base = root / "audio"
            album = base / "Álbum"
            album.mkdir(parents=True)
            source = root / "lista_find.csv"
            url = "https://youtu.be/MoreViews01"
            source.write_text(
                "album,nome,url,titulo_encontrado\n"
                f"Álbum,Consulta original,{url},\n"
                "Álbum,Canção,,Banda - Canção (Ao vivo) [Clipe Oficial]\n"
                "Álbum,Faixa ambígua,,\n"
                "Álbum,,https://www.youtube.com/watch?v=StudioVer01,\n",
                encoding="utf-8",
            )
            selected = ("3 - Título corrigido - Banda.mp3", "5 - Canção (Ao vivo) - Banda.mp3",
                        "8 - Outro título - Banda.mp3")
            kept = ("6 - Canção - Banda.mp3", "9 - Faixa ambígua - Banda.mp3",
                    "10 - Faixa ambígua - Outra banda.mp3")
            for name in (*selected, *kept):
                (album / name).write_bytes(b"mp3")
            logs = root / "downloads" / "lote"
            logs.mkdir(parents=True)
            report = {
                song_key("Álbum", "Consulta original", url): {
                    "album": "Álbum", "status": "concluido", "file": selected[0],
                },
                "new": {
                    "album": "Álbum", "status": "concluido", "file": selected[2],
                    "destination": str(base), "source_url": "https://youtu.be/StudioVer01",
                },
            }
            (logs / "resultado.json").write_text(json.dumps(report), encoding="utf-8")
            with patch("pathlib.Path.cwd", return_value=root), patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(main(["rm", "-f", str(source), "-de", str(base), "-y"]), 0)
            self.assertEqual({file.name for file in album.iterdir()}, set(kept))
            self.assertIn("mais de uma faixa", err.getvalue())

    # Rejeita as flags substituídas sem iniciar qualquer operação.
    def test_removed_flags_are_rejected(self):
        for argv in (["-d", "lista.yaml"], ["--download", "lista.yaml"], ["add", "-dir", "lista.csv"]):
            with patch("sys.stderr", new_callable=io.StringIO), patch("remessa_musicas.processing.media.check_tools") as tools:
                with self.assertRaises(SystemExit) as error:
                    main(argv)
                self.assertEqual(error.exception.code, 2)
                tools.assert_not_called()

    # Aplica os padrões ou as flags com limites positivos, sem consultar o terminal.
    def test_concurrency_choices(self):
        manifest = manifest_from_rows([("Álbum", "Faixa", "https://youtu.be/MoreViews01")])
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input") as prompts:
            for downloads, conversions, expected in ((128, 16, (128, 16)), (None, None, (5, 2)),
                                                      (7, None, (7, 2)), (None, 3, (5, 3))):
                with self.subTest(downloads=downloads, conversions=conversions):
                    args = SimpleNamespace(downloads=downloads, conversions=conversions, yes=False)
                    choose_concurrency(manifest, args)
                    self.assertEqual((manifest["config"]["downloads"], manifest["config"]["conversions"]), expected)
            for downloads, conversions in ((0, None), (None, -1)):
                with self.subTest(downloads=downloads, conversions=conversions), self.assertRaises(ValueError):
                    choose_concurrency(manifest, SimpleNamespace(downloads=downloads, conversions=conversions, yes=False))
        prompts.assert_not_called()

    # Retoma uma fila antiga com os limites atuais e preserva as configurações de tentativas.
    def test_resume_queue_ignores_legacy_concurrency(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            queue = root / "retomada.json"
            manifest = manifest_from_rows([("Álbum", "Faixa", "https://youtu.be/MoreViews01")])
            manifest["config"].update(downloads=9, conversions=4, attempts=7, delay=12)
            item = retry_entry(manifest["songs"][0], manifest, root / "Músicas", root / "logs")
            for flags, expected in (([], (5, 2)), (["-dl", "8", "-c", "3"], (8, 3))):
                queue.write_text(json.dumps({"version": 1, "items": [item]}), encoding="utf-8")
                with (
                    self.subTest(flags=flags),
                    patch("sys.stdin.isatty", return_value=True),
                    patch("remessa_musicas.processing.media.check_tools", return_value=True),
                    patch("remessa_musicas.cli.execute_batch", return_value=True) as download,
                    patch("builtins.input", side_effect=["s"]) as prompts,
                ):
                    self.assertEqual(main(["-r", "-f", str(queue), *flags]), 0)
                    prompts.assert_called_once_with("Retomar 1 música(s)? [s/N] ")
                    [(resumed, _, _)] = download.call_args.args[0]
                    config = resumed["config"]
                    self.assertEqual((config["downloads"], config["conversions"]), expected)
                    self.assertEqual((config["attempts"], config["delay"]), (7, 12))

    # Aceita variantes inequívocas sem alterar nomes de arquivos ou valores com sinais.
    def test_flag_spelling_variants(self):
        parser = build_parser()
        for flag in ("-validate", "--VALIDATE", "–validate", "—validate"):
            args = parser.parse_args([flag, "Minha Lista.YAML", "--de=PASTA Com Espaços"])
            self.assertEqual(args.validate, Path("Minha Lista.YAML"))
            self.assertEqual(args.destination, Path("PASTA Com Espaços"))
        args = parser.parse_args(["--r", "--f", "Lista.CSV", "--y"])
        self.assertIs(args.resume, True)
        self.assertEqual(args.file, "Lista.CSV")
        self.assertTrue(args.yes)
        args = build_add_parser().parse_args(["--FILE=Minha Lista.csv", "-destination", "audio"])
        self.assertEqual(args.file, "Minha Lista.csv")
        self.assertEqual(args.destination, Path("audio"))
        args = parser.parse_args(["--validate=-lista.yaml"])
        self.assertEqual(args.validate, Path("-lista.yaml"))

    # Sugere correções e não inicia downloads quando uma flag desconhecida é usada.
    def test_unknown_flags_and_actionable_errors(self):
        for argv, expected in ((["--validte", "lista.yaml"], "--validate"),
                               (["-r", "--fiel"], "--file"),
                               (["add", "--destinaton", "audio"], "--destination"),
                               (["--validte=lista.yaml"], "--validate"),
                               (["-v"], "esperado um argumento")):
            with self.subTest(argv=argv), patch("sys.stderr", new_callable=io.StringIO) as output, patch("remessa_musicas.processing.media.check_tools") as tools:
                with self.assertRaises(SystemExit) as error:
                    main(argv)
                self.assertEqual(error.exception.code, 2)
                self.assertIn(expected, output.getvalue())
                if "quis dizer" in output.getvalue():
                    self.assertIn("\nVocê quis dizer", output.getvalue())
                tools.assert_not_called()

    # Verifica que a correção só é oferecida depois de concluir as faixas válidas.
    def test_repairs_links_after_downloads(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "lista.csv"
            content = ("album,nome,url\n"
                       "Álbum,Busca,https://www.youtube.com/results?search_query=Busca\n"
                       "Álbum,Demorada,https://youtu.be/OldLink0001\n"
                       "Álbum,Válida,https://youtu.be/GoodLink001\n")
            source.write_text(content, encoding="utf-8")
            audio = root / "audio"
            timed_out = []

            # Simula downloads válidos, uma expiração de prazo e a conversão do áudio.
            async def simulate(command, log):
                if "--skip-download" in command:
                    self.assertNotIn("/results?", command[-1])
                elif command[0] == "yt-dlp":
                    if command[-1].endswith("/OldLink0001"):
                        timed_out.append(command[-1])
                        raise DownloadTimeout("tempo limite")
                    Path(command[command.index("-o") + 1].replace("%(ext)s", "m4a")).write_bytes(b"audio")
                else:
                    Path(command[-1]).write_bytes(b"mp3")

            answers = iter(["s", "s", "https://youtu.be/GoodLink001", "https://youtu.be/NewLink0001", ""])

            # Fornece as respostas e verifica se a faixa válida já foi salva ao pedir correções.
            def respond(prompt):
                if "Corrigir links" in prompt:
                    self.assertTrue((audio / "Álbum" / "3 - Válida - Artista desconhecido.mp3").exists())
                return next(answers)

            with patch("pathlib.Path.cwd", return_value=root), patch("sys.stdin.isatty", return_value=False), patch("remessa_musicas.processing.media.check_tools", return_value=True), patch("remessa_musicas.processing.media.process", simulate), patch("builtins.input", side_effect=respond):
                self.assertEqual(main(["add", "-f", str(source), "-de", str(audio)]), 1)
            queue = root / "downloads" / "retomada.json"
            self.assertEqual([item["name"] for item in json.loads(queue.read_text())["items"]], ["Demorada"])
            self.assertTrue((audio / "Álbum" / "1 - Busca - Artista desconhecido.mp3").exists())
            self.assertEqual(len(timed_out), 1)
            self.assertEqual(source.read_text(encoding="utf-8"), content)

    # Confere o cadastro interativo e o download imediato sem invocar ferramentas externas.
    def test_add_single(self):
        with tempfile.TemporaryDirectory() as temp:
            values = iter(["Meu álbum", "https://youtu.be/Example0001"])
            # Simula o sucesso do processamento da faixa cadastrada no terminal.
            async def fake_execute(*args):
                return True

            with patch("builtins.input", side_effect=lambda _: next(values)), patch("remessa_musicas.processing.media.check_tools", return_value=True), patch("remessa_musicas.cli.execute_with_loading", side_effect=fake_execute) as run:
                self.assertEqual(main(["add", "-de", temp]), 0)
            manifest, destination, resume, logs = run.call_args.args
            self.assertEqual(manifest["songs"][0]["album"], "Meu álbum")
            self.assertEqual(manifest["songs"][0]["name"], "")
            self.assertEqual(destination, Path(temp))
            self.assertTrue(resume)
            self.assertIn("downloads/add-", str(logs))

    # Confere o carregamento de lotes de arquivos e a confirmação antes de baixar.
    def test_add_from_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "lista.csv"
            path.write_text("album,nome,url\nÁlbum 1,Faixa 1,https://youtu.be/OneVideo001\nÁlbum 2,Faixa 2,https://youtu.be/TwoVideo001\n", encoding="utf-8")
            # Simula o sucesso do processamento da remessa importada do CSV.
            async def fake_execute(*args):
                return True

            with patch("remessa_musicas.processing.media.check_tools", return_value=True), patch("remessa_musicas.cli.execute_with_loading", side_effect=fake_execute) as run, patch("builtins.input", return_value="s"):
                self.assertEqual(main(["add", "-f", str(path)]), 0)
            self.assertEqual(run.call_args.args[0]["albums"], ["Álbum 1", "Álbum 2"])

    # Verifica aliases e conflitos nas flags com prefixos compartilhados.
    def test_flags(self):
        parser = build_parser()
        for short, long, field in (("-v", "--validate", "validate"), ("-r", "--resume", "resume")):
            self.assertEqual(getattr(parser.parse_args([short, "test.yaml"]), field), Path("test.yaml"))
            self.assertEqual(getattr(parser.parse_args([long, "test.yaml"]), field), Path("test.yaml"))
        self.assertTrue(parser.parse_args(["-dg"]).diagnose)
        args = parser.parse_args(["-v", "test.yaml", "-de", "audio", "-y"])
        self.assertEqual(args.destination, Path("audio"))
        self.assertTrue(args.yes)
        with patch("sys.stderr", new_callable=io.StringIO) as output:
            with self.assertRaises(SystemExit) as error:
                parser.parse_args(["-dg", "-v", "test.yaml"])
            self.assertEqual(error.exception.code, 2)
            self.assertIn("argumentos inválidos", output.getvalue())

    # Garante que validar não exige ferramentas de download instaladas.
    def test_validation_without_external_tools(self):
        with patch("remessa_musicas.processing.media.check_tools") as tools:
            self.assertEqual(main(["-v", "exemplos/remessa.yaml"]), 0)
            tools.assert_not_called()


class ManifestTests(unittest.TestCase):
    # Usa a configuração padrão ao ler limites antigos em um arquivo YAML.
    def test_ignores_legacy_yaml_concurrency(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "remessa.yaml"
            path.write_text(
                "execucao:\n"
                "  downloads_simultaneos: 9\n"
                "  conversoes_simultaneas: 4\n"
                "  tentativas: 7\n"
                "  intervalo_tentativas: 12\n"
                "albuns:\n"
                "  - nome: Álbum\n"
                "    musicas:\n"
                "      - nome: Faixa\n"
                "        url: https://youtu.be/MoreViews01\n",
                encoding="utf-8",
            )
            self.assertEqual(read_manifest(path)["config"], {"downloads": 5, "conversions": 2, "attempts": 7, "delay": 12})

    # Evita o mesmo vídeo no álbum, inclusive com URLs diferentes e parâmetros extras.
    def test_duplicate_video_links(self):
        rows = [("Álbum", "Primeira", "https://www.youtube.com/watch?v=AbC12345678&list=lista"),
                ("Álbum", "Mesmo link", "https://www.youtube.com/watch?v=AbC12345678&list=lista"),
                ("Álbum", "Curto", "https://youtu.be/AbC12345678?t=30"),
                ("Álbum", "Short", "https://www.youtube.com/shorts/AbC12345678"),
                ("Álbum", "Outro vídeo", "https://music.youtube.com/watch?v=abc12345678"),
                ("Outro álbum", "Permitida", "https://youtu.be/AbC12345678")]
        with patch("sys.stderr", new_callable=io.StringIO) as warnings:
            manifest = manifest_from_rows(rows)
        self.assertEqual([song["name"] for song in manifest["songs"]], ["Primeira", "Outro vídeo", "Permitida"])
        self.assertEqual(warnings.getvalue().count("link repetido"), 3)

    # Agrupa linhas de um álbum, ignora duplicatas e rejeita listas malformadas.
    def test_import_formats(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "lista.txt"
            path.write_text("# Comentário\nÁlbum | Faixa 1 | https://youtu.be/OneVideo001\nÁlbum | Faixa 2 | https://youtu.be/TwoVideo001\n", encoding="utf-8")
            manifest = read_song_list(path)
            self.assertEqual(manifest["albums"], ["Álbum"])
            self.assertEqual(len(manifest["songs"]), 2)
            path.write_text("Álbum | Faixa | https://youtu.be/OneVideo001\nÁlbum | Faixa | https://youtu.be/TwoVideo001\n", encoding="utf-8")
            with patch("sys.stderr", new_callable=io.StringIO) as warnings:
                manifest = read_song_list(path)
            self.assertEqual(len(manifest["songs"]), 1)
            self.assertEqual(manifest["songs"][0]["url"], "https://youtu.be/OneVideo001")
            self.assertIn("música repetida", warnings.getvalue())
            path.write_text("linha incompleta\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "linha 1"):
                read_song_list(path)

    # Confirma que o Linux usa a pasta de músicas definida em XDG_MUSIC_DIR.
    def test_music_directory_linux_xdg(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            (home / ".config").mkdir()
            (home / ".config" / "user-dirs.dirs").write_text('XDG_MUSIC_DIR="$HOME/Músicas"\n')
            with patch("pathlib.Path.home", return_value=home), patch("sys.platform", "linux"):
                self.assertEqual(music_directory(), home / "Músicas")

    # Verifica se a limpeza mantém as três sessões mais recentes e preserva o relatório.
    def test_prune_keeps_three_latest_sessions_and_state(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "resultado.json").write_text("{}")
            sessions = root / "sessoes"
            sessions.mkdir()
            for number in range(5):
                folder = sessions / str(number)
                folder.mkdir()
                (folder / "execucao.log").write_text("log")
            prune_sessions(sessions)
            self.assertEqual(sorted(path.name for path in sessions.iterdir()), ["2", "3", "4"])
            self.assertTrue((root / "resultado.json").exists())

    # Verifica a rejeição de caminhos inseguros e do formato antigo, além do descarte de nomes repetidos.
    def test_rejects_path_traversal_and_duplicate_names(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "remessa.yaml"
            path.write_text('albuns:\n  - nome: "../fora"\n    musicas:\n      - nome: Teste\n        url: https://youtu.be/Example0001\n')
            with self.assertRaises(ValueError):
                read_manifest(path)
            path.write_text('albuns:\n  - nome: Dentro\n    musicas:\n      - nome: Teste\n        url: https://youtu.be/OneVideo001\n      - nome: teste\n        url: https://youtu.be/TwoVideo001\n')
            with patch("sys.stderr", new_callable=io.StringIO) as warnings:
                manifest = read_manifest(path)
            self.assertEqual(len(manifest["songs"]), 1)
            self.assertEqual(manifest["songs"][0]["url"], "https://youtu.be/OneVideo001")
            self.assertIn("música repetida", warnings.getvalue())
            path.write_text('pasta: Antigo\nmusicas:\n  - nome: Teste\n    url: https://youtu.be/OneVideo001\n')
            with self.assertRaisesRegex(ValueError, "formato antigo"):
                read_manifest(path)

    # Confirma que faixas com o mesmo nome em álbuns diferentes recebem chaves distintas.
    def test_two_albums_allow_same_song_name_and_have_distinct_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "remessa.yaml"
            path.write_text('albuns:\n  - nome: Álbum 1\n    musicas:\n      - nome: Faixa\n        url: https://youtu.be/same\n  - nome: Álbum 2\n    musicas:\n      - nome: Faixa\n        url: https://youtu.be/same\n')
            manifest = read_manifest(path)
            self.assertEqual(manifest["albums"], ["Álbum 1", "Álbum 2"])
            self.assertEqual(len({song["key"] for song in manifest["songs"]}), 2)


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    # Simula 59 posições, corrige pendências em outra ordem e reaproveita uma posição liberada.
    def test_indexes_fill_gaps_and_keep_pending_slots(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            logs = root / "logs"
            album = root / "Álbum"
            album.mkdir()
            manifest = manifest_from_rows([("Álbum", f"Faixa {i}", f"https://youtu.be/Video{i:06d}") for i in range(1, 60)])
            songs = assign_indexes(manifest["songs"], {"items": []}, root, logs, {})
            self.assertEqual([song["index"] for song in songs], list(range(1, 60)))
            items = []
            for song in songs:
                index = song["index"]
                if index in {2, 17}:
                    original = retry_entry(song, manifest, root, logs)
                    items.append({**original, "original_url": original["url"], "url": f"https://youtu.be/Fixed{index:06d}"})
                elif index != 11:
                    (album / f"{index} - Faixa.mp3").touch()
            queue = {"items": items}
            restored = assign_indexes([manifest["songs"][16], manifest["songs"][1]], queue, root, logs, {})
            self.assertEqual([song["index"] for song in restored], [17, 2])
            self.assertTrue(all("Fixed" in song["url"] for song in restored))
            new_song = manifest_from_rows([("Álbum", "Avulsa", "https://youtu.be/Extra000001")])["songs"]
            self.assertEqual(assign_indexes(new_song, queue, root, root / "avulsa", {})[0]["index"], 11)

    # Confirma que um processo travado é encerrado e registrado como timeout.
    async def test_download_timeout_stops_subprocess(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / "execucao.log"
            spawn = asyncio.create_subprocess_exec
            children = []

            # Inicia um subprocesso demorado para que o teste verifique se ele é encerrado.
            async def start(*command, **options):
                child = await spawn(sys.executable, "-c", "import time; time.sleep(30)", **options)
                children.append(child)
                return child

            with patch("remessa_musicas.processing.media.DOWNLOAD_TIMEOUT", 0.1), patch("remessa_musicas.processing.media.asyncio.create_subprocess_exec", side_effect=start):
                with self.assertRaises(DownloadTimeout):
                    await process(["yt-dlp", "https://youtu.be/GoodLink001"], log)
            self.assertIsNotNone(children[0].returncode)
            self.assertIn("excedeu o prazo", log.read_text())

    # A capa deve preservar todos os pacotes de áudio e os metadados do MP3.
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg e FFprobe necessários")
    async def test_attach_cover_preserves_complete_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "convertido.mp3"
            await asyncio.to_thread(subprocess.run, [
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x64",
                "-frames:v", "1", "-threads:v", "1", str(root / "metadata.png")
            ], check=True)
            await asyncio.to_thread(subprocess.run, [
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=90",
                "-metadata", "title=Faixa completa", "-metadata", "artist=Artista", str(audio)
            ], check=True)
            covered = await attach_cover(audio, root, root / "ffmpeg.log")
            details = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(covered)
            ]))
            self.assertTrue(any(stream["disposition"]["attached_pic"] for stream in details["streams"]))
            self.assertEqual(details["format"]["tags"]["title"], "Faixa completa")
            self.assertEqual(details["format"]["tags"]["artist"], "Artista")
            self.assertAlmostEqual(float(details["format"]["duration"]), 90, delta=0.1)
            hashes = [subprocess.check_output([
                "ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-c", "copy", "-f", "hash", "-"
            ]) for path in (audio, covered)]
            self.assertEqual(hashes[0], hashes[1])

    # Garante que as duas etapas possam trabalhar juntas com seus próprios limites.
    async def test_independent_concurrency_limits(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = manifest_from_rows([("Álbum", str(index), f"https://youtu.be/video00000{index}") for index in range(4)])
            manifest["_retry_file"] = root / "retomada.json"
            manifest["config"].update(downloads=1, conversions=1)
            active = set()
            overlapping = asyncio.Event()

            # Simula as duas ferramentas e registra quando download e conversão rodam juntos.
            async def fake_process(command, log):
                tool = command[0]
                self.assertNotIn(tool, active)
                active.add(tool)
                if len(active) == 2:
                    overlapping.set()
                try:
                    await asyncio.sleep(0.005)
                    if command[0] == "yt-dlp":
                        Path(command[command.index("-o") + 1].replace("%(ext)s", "webm")).write_bytes(b"audio")
                    else:
                        self.assertEqual(command.count("-threads"), 2)
                        await asyncio.wait_for(overlapping.wait(), timeout=1)
                        Path(command[-1]).write_bytes(b"mp3")
                finally:
                    active.remove(tool)

            with patch("remessa_musicas.processing.media.process", fake_process):
                self.assertTrue(await execute(manifest, root / "audio", False, root / "logs"))
            self.assertTrue(overlapping.is_set())

    # Mantém a faixa com falha de armazenamento na fila e conclui as demais.
    async def test_album_directory_failure_does_not_cancel_batch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            destination = root / "audio"
            destination.mkdir()
            (destination / "Bloqueado").touch()
            logs = root / "logs"
            retry_path = root / "retomada.json"
            manifest = manifest_from_rows([
                ("Bloqueado", "Primeira", "https://youtu.be/OneVideo001"),
                ("Disponível", "Segunda", "https://youtu.be/TwoVideo001"),
            ])
            manifest["format"] = "original"
            manifest["_retry_file"] = retry_path
            stages = {}

            # Cria o arquivo de áudio esperado sem chamar o yt-dlp.
            async def fake_process(command, log):
                output = command[command.index("-o") + 1].replace("%(ext)s", "webm")
                Path(output).write_bytes(b"audio")

            with patch("remessa_musicas.processing.media.process", fake_process):
                self.assertFalse(await execute(manifest, destination, False, logs, stages=stages))

            first, second = manifest["songs"]
            self.assertEqual(stages, {first["key"]: "falhou", second["key"]: "concluido"})
            self.assertTrue((destination / "Disponível" / "Segunda.webm").is_file())
            pending = json.loads(retry_path.read_text())["items"]
            self.assertEqual([item["name"] for item in pending], ["Primeira"])

    # Detecta duplicatas surgidas na retomada antes de enfileirar downloads concorrentes.
    async def test_duplicate_links_before_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            manifest = manifest_from_rows([("Álbum", "Primeira", "https://youtu.be/OneVideo001"), ("Álbum", "Segunda", "https://youtu.be/TwoVideo001")])
            manifest["songs"][1]["url"] = "https://www.youtube.com/watch?v=OneVideo001&list=radio"
            manifest["_retry_file"] = root / "retomada.json"
            called = []

            # Registra a faixa processada e simula uma falha de conexão.
            async def fail(song, *args, **kwargs):
                called.append(song["name"])
                return {"status": "falhou", "error": "sem conexão", "repair_link": True}

            with patch("remessa_musicas.processing.pipeline.run_song", fail), patch("sys.stderr", new_callable=io.StringIO) as warnings:
                self.assertFalse(await execute(manifest, root / "audio", False, root / "logs"))
            self.assertEqual(called, ["Primeira"])
            self.assertIn("link repetido", warnings.getvalue())
            self.assertEqual(len(json.loads((root / "retomada.json").read_text())["items"]), 1)

    # Simula volumes diferentes entre /tmp e Músicas durante a publicação do MP3.
    async def test_conversion_publishes_across_filesystems(self):
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp) / "Músicas"
            logs = Path(temp) / "logs"
            song = {"album": "teste", "name": "musics1", "url": "https://youtu.be/Example0001", "key": "faixa"}
            manifest = {"format": "mp3", "quality": 192, "config": {"attempts": 1, "delay": 0}}
            original_replace = os.replace

            # Gera arquivos fictícios para as etapas de download e conversão.
            async def fake_process(command, log):
                if command[0] == "yt-dlp":
                    Path(command[command.index("-o") + 1].replace("%(ext)s", "webm")).write_bytes(b"audio")
                else:
                    Path(command[-1]).write_bytes(b"mp3")

            # Simula o erro de mover um arquivo entre volumes sem uma cópia intermediária.
            def different_volumes(source, destination):
                if Path(destination).parent == audio / "teste" and Path(source).parent.parent != audio / "teste":
                    raise OSError(errno.EXDEV, "Invalid cross-device link")
                original_replace(source, destination)

            with patch("remessa_musicas.processing.media.process", fake_process), patch("remessa_musicas.processing.pipeline.os.replace", side_effect=different_volumes):
                result = await run_song(song, manifest, audio, asyncio.Semaphore(1), asyncio.Semaphore(1), logs)
            self.assertEqual(result["status"], "concluido")
            self.assertEqual((audio / "teste" / "musics1.mp3").read_bytes(), b"mp3")
            self.assertFalse(list((audio / "teste").glob(".musics-*")))

    # Confirma que o áudio e o log são gravados em diretórios separados.
    async def test_audio_and_logs_use_separate_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            audio = Path(temp) / "Músicas"
            logs = Path(temp) / "projeto" / "downloads" / "Lote"
            audio.mkdir(parents=True)
            song = {"album": "Lote", "name": "Exemplo", "url": "https://youtu.be/Example0001", "key": "faixa"}
            manifest = {"format": "original", "config": {"attempts": 1, "delay": 0}}

            # Grava o áudio fictício e uma mensagem no arquivo de log.
            async def fake_process(command, log):
                Path(command[command.index("-o") + 1].replace("%(ext)s", "webm")).write_bytes(b"audio")
                log.write_text("processado")

            with patch("remessa_musicas.processing.media.process", fake_process):
                result = await run_song(song, manifest, audio, asyncio.Semaphore(1), asyncio.Semaphore(1), logs)
            self.assertEqual(result["status"], "concluido")
            self.assertTrue((audio / "Lote" / "Exemplo.webm").exists())
            self.assertTrue((logs / "faixa" / "execucao.log").exists())
            self.assertFalse(list(logs.rglob("*.webm")))

    # Confere a animação, sua limpeza e a ausência de códigos de terminal em logs.
    async def test_loading_indicator_cleanup(self):
        terminal = io.StringIO()
        with patch.object(terminal, "isatty", return_value=True), patch("sys.stderr", terminal), patch.dict("os.environ", {"TERM": "xterm-256color"}):
            async with loading_indicator():
                await asyncio.sleep(0.15)
        self.assertIn("0/0", terminal.getvalue())
        self.assertIn("\033[?25h", terminal.getvalue())
        self.assertTrue(terminal.getvalue().endswith("\r\033[2K"))
        redirected = io.StringIO()
        with patch("sys.stderr", redirected):
            async with loading_indicator():
                await asyncio.sleep(0)
        self.assertEqual(redirected.getvalue(), "")

    # Confere contadores reais, largura responsiva e suporte a terminais sem cores.
    async def test_progress_counters_and_terminal_fallback(self):
        progress = {"states": {"a": "concluido", "b": "falhou", "c": "download", "d": "conversao", "e": "fila"}, "started": 100, "unicode": True}
        with patch("remessa_musicas.terminal.time.monotonic", return_value=165), patch.dict("os.environ", {"NO_COLOR": "1"}):
            for width in (30, 55, 80, 120):
                with patch("remessa_musicas.terminal.shutil.get_terminal_size", return_value=os.terminal_size((width, 24))):
                    line = loading_line(progress, "⠋")
                self.assertLess(len(line), width)
                self.assertIn("2/5", line)
                self.assertIn("01:05", line)
                self.assertNotIn("\033", line)
            self.assertIn("download 1", line)
            self.assertIn("conversão 1", line)
        terminal = io.StringIO()
        with patch.object(terminal, "isatty", return_value=True), patch("sys.stderr", terminal), patch.dict("os.environ", {"TERM": "dumb"}):
            async with loading_indicator(progress):
                await asyncio.sleep(0)
        self.assertEqual(terminal.getvalue(), "")

    # Confere se a animação é limpa mesmo ao cancelar o processamento.
    async def test_loading_indicator_cancelled(self):
        terminal = io.StringIO()
        with patch.object(terminal, "isatty", return_value=True), patch("sys.stderr", terminal), patch.dict("os.environ", {"TERM": "xterm-256color"}):
            with self.assertRaises(asyncio.CancelledError):
                async with loading_indicator():
                    await asyncio.sleep(0)
                    raise asyncio.CancelledError
        self.assertTrue(terminal.getvalue().endswith("\r\033[2K"))

    # Confirma que a retomada reaproveita faixas concluídas e refaz as que perderam o arquivo.
    async def test_completion_and_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp)
            songs = [{"album": album, "name": "Faixa", "url": "https://youtu.be/faixa", "key": album} for album in ("um", "dois")]
            manifest = {"songs": songs, "config": {"downloads": 5, "conversions": 2}, "_retry_file": dest / "retomada.json"}
            called = []

            # Registra a chamada, grava um MP3 fictício e retorna o resultado da faixa.
            async def fake_run(song, config, destination, dl_limit, cv_limit, logs, *, stages=None):
                called.append(song["album"])
                await asyncio.sleep(0.01 if song["album"] == "um" else 0)
                album_dir = destination / song["album"]
                album_dir.mkdir(exist_ok=True)
                (album_dir / "Faixa.mp3").write_bytes(b"audio")
                return {"status": "concluido", "album": song["album"], "file": "Faixa.mp3"}

            with patch("remessa_musicas.processing.pipeline.run_song", fake_run):
                self.assertTrue(await execute(manifest, dest, False))
                self.assertTrue(await execute(manifest, dest, True))
            self.assertEqual(called, ["um", "dois"])
            self.assertTrue((dest / "resultado.json").is_file())
            self.assertEqual(len(list((dest / "sessoes").iterdir())), 2)
            (dest / "um" / "Faixa.mp3").unlink()
            with patch("remessa_musicas.processing.pipeline.run_song", fake_run):
                self.assertTrue(await execute(manifest, dest, True))
            self.assertEqual(called, ["um", "dois", "um"])

    # Verifica persistência de falhas e retomada de uma faixa ou de toda a fila.
    async def test_retry_queue_and_single_or_batch_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            queue = root / "retomada.json"
            source = root / "lista.txt"
            source.write_text("Álbum | Um | https://youtu.be/OneVideo001\nÁlbum | Dois | https://youtu.be/TwoVideo001\n", encoding="utf-8")
            manifest = read_song_list(source)
            manifest["_retry_file"] = queue

            # Simula uma falha de conexão que deve permanecer na fila de retomada.
            async def fail(song, *args, **kwargs):
                return {"status": "falhou", "error": "sem conexão", "repair_link": True}

            with patch("remessa_musicas.processing.pipeline.run_song", fail):
                self.assertFalse(await execute(manifest, root / "audio", False, root / "logs"))
            self.assertEqual(len(json.loads(queue.read_text())["items"]), 2)

            # Cria o áudio e confirma a conclusão da faixa retomada.
            async def succeed(song, manifest, destination, *args, **kwargs):
                folder = destination / song["album"]
                folder.mkdir(exist_ok=True)
                (folder / (song["name"] + ".mp3")).write_bytes(b"audio")
                return {"status": "concluido", "album": song["album"], "file": song["name"] + ".mp3"}

            # main executa seu próprio loop; roda em thread para testar o comando real.
            with patch("remessa_musicas.processing.pipeline.run_song", succeed), patch("remessa_musicas.processing.media.check_tools", return_value=True), patch("pathlib.Path.cwd", return_value=root):
                (root / "downloads").mkdir()
                default_queue = root / "downloads" / "retomada.json"
                queue.replace(default_queue)
                self.assertEqual(await asyncio.to_thread(main, ["-r", "-y"]), 0)
                remaining = json.loads(default_queue.read_text())["items"]
                self.assertEqual(len(remaining), 1)
                with patch("remessa_musicas.processing.pipeline.run_song", fail), patch("builtins.input", side_effect=["s", "s", "https://example.com/invalido", "https://youtu.be/Replace0001"]), patch("sys.stderr", new_callable=io.StringIO) as warnings:
                    self.assertEqual(await asyncio.to_thread(main, ["-r", "-f"]), 1)
                edited = json.loads(default_queue.read_text())["items"]
                self.assertEqual(len(edited), 1)
                self.assertEqual(edited[0]["url"], "https://youtu.be/Replace0001")
                self.assertIn("link HTTPS direto", warnings.getvalue())
                with patch("builtins.input", side_effect=["s"]):
                    self.assertEqual(await asyncio.to_thread(main, ["-r", "-f", str(default_queue)]), 0)
                self.assertEqual(json.loads(default_queue.read_text())["items"], [])
                self.assertEqual(await asyncio.to_thread(main, ["-r", "-f", str(default_queue), "-y"]), 0)


if __name__ == "__main__":
    unittest.main()
