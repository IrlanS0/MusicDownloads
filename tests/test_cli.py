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
from remessa_musicas.tracks.manifest import manifest_from_rows, read_song_list, song_key
from remessa_musicas.processing.pipeline import execute, run_song
from remessa_musicas.processing.state import assign_indexes, lock_state, prune_sessions, retry_entry, state_directory
from remessa_musicas.processing.media import DownloadTimeout, attach_cover, process
from remessa_musicas.tracks.metadata import track_names
from remessa_musicas.tracks.search import search_songs
from remessa_musicas.terminal import loading_indicator, loading_line


class CommandTests(unittest.TestCase):
    # Usa um diretório de estado isolado para cada comando de teste.
    def setUp(self):
        self.test_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state_home = self.test_root / "state"
        self.app_state = self.state_home / "musicdownloads"
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state_home)}))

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
                saved = self.app_state / "retomada.json"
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
            self.assertFalse((root / "downloads").exists())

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
            for extension, content in (("csv", "album,nome\nÁlbum,Faixa\nÁlbum,Faixa\n"), ("txt", "Álbum | Faixa | https://youtu.be/ignored\n")):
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

    # Exercita o histórico compartilhado, equivalência de links e seleção de versões.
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
            logs = self.app_state / "lote"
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

    # Usa apenas um caminho absoluto da configuração XDG e respeita o padrão do Ubuntu.
    def test_state_directory_respects_absolute_xdg_state_home(self):
        self.assertEqual(state_directory(), self.app_state)
        self.assertFalse(self.app_state.exists())
        home = self.test_root / "home"
        with patch("pathlib.Path.home", return_value=home):
            for value in ("", "estado-relativo"):
                with self.subTest(value=value), patch.dict(os.environ, {"XDG_STATE_HOME": value}):
                    self.assertEqual(state_directory(), home / ".local" / "state" / "musicdownloads")

    # Cancela a limpeza ou apaga só arquivos, incluindo a fila e os logs aninhados.
    def test_remove_cache_preserves_directories_and_audio(self):
        sessions = self.app_state / "lote" / "sessoes"
        sessions.mkdir(parents=True)
        queue = self.app_state / "retomada.json"
        log = sessions / "execucao.log"
        audio = self.test_root / "Faixa.mp3"
        queue.write_text('{"version": 1, "items": []}', encoding="utf-8")
        log.write_text("teste", encoding="utf-8")
        audio.write_bytes(b"audio")
        (sessions / "atalho").symlink_to(audio)
        with patch("builtins.input", return_value="n") as deny:
            self.assertEqual(main(["rm", "--cache"]), 0)
        deny.assert_called_once()
        self.assertTrue(queue.is_file())
        self.assertTrue(log.is_file())
        with patch("builtins.input", return_value="s") as confirm:
            self.assertEqual(main(["rm", "--cache"]), 0)
        confirm.assert_called_once()
        self.assertTrue(sessions.is_dir())
        self.assertEqual(set(self.app_state.rglob("*")), {sessions, sessions.parent})
        self.assertEqual(audio.read_bytes(), b"audio")
        with patch("remessa_musicas.processing.media.check_tools") as tools:
            self.assertEqual(main(["-r", "-f", "-y"]), 0)
        tools.assert_not_called()
        self.assertFalse(queue.exists())
        log.write_text("novo arquivo", encoding="utf-8")
        with patch("builtins.input") as prompts:
            self.assertEqual(main(["rm", "--cache", "-y"]), 0)
        prompts.assert_not_called()
        self.assertTrue(sessions.is_dir())
        self.assertFalse(log.exists())

    # Apaga o diretório do aplicativo com -F ou --force, preservando o restante da árvore.
    def test_remove_cache_force_is_repeatable_and_does_not_follow_links(self):
        other_app = self.state_home / "outro-app"
        other_app.mkdir(parents=True)
        external = other_app / "arquivo.log"
        external.write_text("preservar", encoding="utf-8")
        for flag in ("-F", "--force"):
            with self.subTest(flag=flag), patch("builtins.input") as prompts:
                self.app_state.mkdir()
                (self.app_state / "lote").mkdir()
                (self.app_state / "atalho").symlink_to(other_app, target_is_directory=True)
                self.assertEqual(main(["rm", "--cache", flag]), 0)
                self.assertFalse(self.app_state.exists())
                self.assertEqual(external.read_text(encoding="utf-8"), "preservar")
                self.assertEqual(main(["rm", "--cache", flag]), 0)
                prompts.assert_not_called()

    # Impede a limpeza se o próprio diretório do aplicativo for um link.
    def test_remove_cache_rejects_symlink_as_state_directory(self):
        self.state_home.mkdir()
        target = self.test_root / "Músicas"
        target.mkdir()
        audio = target / "Faixa.mp3"
        audio.write_bytes(b"audio")
        self.app_state.symlink_to(target, target_is_directory=True)
        for flag in ("-y", "-F"):
            with self.subTest(flag=flag), patch("sys.stderr", new_callable=io.StringIO):
                self.assertEqual(main(["rm", "--cache", flag]), 2)
            self.assertTrue(self.app_state.is_symlink())
            self.assertEqual(audio.read_bytes(), b"audio")

    # Impede a limpeza enquanto outro comando estiver operando no mesmo estado.
    @unittest.skipUnless(os.name == "posix", "requer bloqueio de arquivos POSIX")
    def test_remove_cache_will_not_interrupt_another_command(self):
        self.app_state.mkdir(parents=True)
        log = self.app_state / "busca.log"
        log.write_text("em andamento", encoding="utf-8")
        with lock_state(), patch("sys.stderr", new_callable=io.StringIO) as errors:
            self.assertEqual(main(["rm", "--cache", "-F"]), 2)
            self.assertIn("em andamento", errors.getvalue())
            self.assertTrue(log.is_file())
        self.assertEqual(main(["rm", "--cache", "-F"]), 0)
        self.assertFalse(self.app_state.exists())

    # Mantém -f como opção de arquivo e rejeita combinações ambíguas ou sem efeito.
    def test_remove_cache_flag_conflicts(self):
        parser = build_add_parser("rm")
        self.assertEqual(parser.parse_args(["-f", "lista.csv"]).file, "lista.csv")
        self.assertEqual(parser.parse_args(["--FILE", "lista.csv"]).file, "lista.csv")
        for flags in (["-F"], ["--force"], ["--cache", "-f"],
                      ["--cache", "-de", str(self.test_root)]):
            with self.subTest(flags=flags), patch("sys.stderr", new_callable=io.StringIO), patch("builtins.input") as prompts:
                with self.assertRaises(SystemExit) as error:
                    main(["rm", *flags])
                self.assertEqual(error.exception.code, 2)
                prompts.assert_not_called()
        self.assertFalse(self.app_state.exists())

    # Rejeita as flags substituídas sem iniciar qualquer operação.
    def test_removed_flags_are_rejected(self):
        for argv in (["-d", "lista.csv"], ["--download", "lista.csv"], ["add", "-dir", "lista.csv"]):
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

    # Importa a fila e o histórico antigos sem substituir pendências nem arquivos pessoais.
    def test_legacy_state_migrates_from_previous_working_directory(self):
        cwd = self.test_root / "projeto"
        legacy = cwd / "downloads"
        logs = legacy / "lista-12345678"
        logs.mkdir(parents=True)
        personal = legacy / "Faixa.mp3"
        personal.write_bytes(b"audio")
        destination = self.test_root / "Músicas"
        manifest = manifest_from_rows([
            ("Álbum", "Primeira", "https://youtu.be/OneVideo001"),
            ("Álbum", "Segunda", "https://youtu.be/TwoVideo001"),
        ])
        first, second = manifest["songs"]
        report = {"status": "falhou", "album": "Álbum"}
        (logs / "resultado.json").write_text(json.dumps({first["key"]: report}), encoding="utf-8")
        legacy_entry = retry_entry(first, manifest, destination, logs)
        (legacy / "retomada.json").write_text(
            json.dumps({"version": 1, "items": [legacy_entry]}), encoding="utf-8"
        )
        self.app_state.mkdir(parents=True)
        current_entry = retry_entry(second, manifest, destination, self.app_state / "lista-87654321")
        queue = self.app_state / "retomada.json"
        queue.write_text(json.dumps({"version": 1, "items": [current_entry]}), encoding="utf-8")
        with patch("pathlib.Path.cwd", return_value=cwd), \
             patch("remessa_musicas.processing.media.check_tools", return_value=True), \
             patch("remessa_musicas.cli.execute_batch", return_value=True):
            self.assertEqual(main(["-r", "-f", "-y"]), 0)
            self.assertEqual(main(["-r", "-f", "-y"]), 0)
        imported_logs = self.app_state / logs.name
        expected = [current_entry, {**legacy_entry, "logs": str(imported_logs)}]
        items = json.loads(queue.read_text(encoding="utf-8"))["items"]
        self.assertEqual(items, expected)
        self.assertEqual(json.loads((imported_logs / "resultado.json").read_text()), {first["key"]: report})
        self.assertEqual(personal.read_bytes(), b"audio")

    # Aceita variantes inequívocas sem alterar nomes de arquivos ou valores com sinais.
    def test_flag_spelling_variants(self):
        parser = build_parser()
        for flag in ("-validate", "--VALIDATE", "–validate", "—validate"):
            args = parser.parse_args([flag, "Minha Lista.CSV", "--de=PASTA Com Espaços"])
            self.assertEqual(args.validate, Path("Minha Lista.CSV"))
            self.assertEqual(args.destination, Path("PASTA Com Espaços"))
        args = parser.parse_args(["--r", "--f", "Lista.CSV", "--y"])
        self.assertIs(args.resume, True)
        self.assertEqual(args.file, "Lista.CSV")
        self.assertTrue(args.yes)
        args = build_add_parser().parse_args(["--FILE=Minha Lista.csv", "-destination", "audio"])
        self.assertEqual(args.file, "Minha Lista.csv")
        self.assertEqual(args.destination, Path("audio"))
        args = parser.parse_args(["--validate=-lista.csv"])
        self.assertEqual(args.validate, Path("-lista.csv"))

    # Sugere correções e não inicia downloads quando uma flag desconhecida é usada.
    def test_unknown_flags_and_actionable_errors(self):
        for argv, expected in ((["--validte", "lista.csv"], "--validate"),
                               (["-r", "--fiel"], "--file"),
                               (["add", "--destinaton", "audio"], "--destination"),
                               (["--validte=lista.csv"], "--validate"),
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
            queue = self.app_state / "retomada.json"
            self.assertEqual([item["name"] for item in json.loads(queue.read_text())["items"]], ["Demorada"])
            self.assertTrue((audio / "Álbum" / "1 - Busca - Artista desconhecido.mp3").exists())
            self.assertEqual(len(timed_out), 1)
            self.assertEqual(source.read_text(encoding="utf-8"), content)

    # Confere o cadastro interativo e o download imediato sem invocar ferramentas externas.
    def test_add_single(self):
        with tempfile.TemporaryDirectory() as temp:
            values = ["Meu álbum", "https://youtu.be/Example0001"]
            # Simula o sucesso do processamento da faixa cadastrada no terminal.
            async def fake_execute(*args):
                return True

            with patch("builtins.input", side_effect=values) as prompts, patch("remessa_musicas.processing.media.check_tools", return_value=True), patch("remessa_musicas.cli.execute_with_loading", side_effect=fake_execute) as run:
                self.assertEqual(main(["add", "-de", temp]), 0)
            self.assertEqual(prompts.call_count, 2)
            manifest, destination, resume, logs = run.call_args.args
            self.assertEqual(len(manifest["songs"]), 1)
            self.assertEqual(manifest["songs"][0]["album"], "Meu álbum")
            self.assertEqual(manifest["songs"][0]["name"], "")
            self.assertEqual(manifest["songs"][0]["url"], values[1])
            self.assertEqual(destination, Path(temp))
            self.assertTrue(resume)
            self.assertEqual(logs.parent, self.app_state)
            self.assertTrue(logs.name.startswith("add-"))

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

    # Reúne a sequência em uma única remessa e permite corrigir links após os downloads.
    def test_add_multiple_links_in_entry_order(self):
        urls = ["https://youtu.be/OneVideo001", "link inválido", "https://youtu.be/TwoVideo001"]
        for flag, ending in (("-re", ""), ("--repeat", EOFError)):
            with (
                self.subTest(flag=flag),
                patch("builtins.input", side_effect=["Meu álbum", f" {urls[0]} ", *urls[1:], ending]) as prompts,
                patch("remessa_musicas.processing.media.check_tools", return_value=True),
                patch("remessa_musicas.cli.execute_batch", return_value=True) as download,
            ):
                self.assertEqual(main(["add", flag, "-de", str(self.test_root)]), 0)
                self.assertEqual(prompts.call_count, 5)
                download.assert_awaited_once()
                [(manifest, destination, _)] = download.call_args.args[0]
                self.assertEqual(destination, self.test_root)
                self.assertEqual(manifest["albums"], ["Meu álbum"])
                self.assertEqual([(song["album"], song["url"]) for song in manifest["songs"]],
                                 [("Meu álbum", url) for url in urls])
                self.assertTrue(download.call_args.kwargs["offer_repair"])

    # Encerra uma lista vazia sem verificar ferramentas nem iniciar o processamento.
    def test_add_without_links(self):
        for value in ("", "   ", EOFError):
            with (
                self.subTest(value=value),
                patch("builtins.input", side_effect=["Álbum", value]),
                patch("remessa_musicas.processing.media.check_tools") as tools,
                patch("remessa_musicas.cli.execute_batch") as download,
            ):
                self.assertEqual(main(["add", "-re"]), 0)
                tools.assert_not_called()
                download.assert_not_called()

    # Preserva o erro de entrada encerrada antes de informar o álbum.
    def test_add_eof_before_album(self):
        with (
            patch("builtins.input", side_effect=EOFError),
            patch("sys.stderr", new_callable=io.StringIO) as errors,
            patch("remessa_musicas.processing.media.check_tools") as tools,
        ):
            self.assertEqual(main(["add", "-re"]), 2)
        self.assertIn("Erro:", errors.getvalue())
        tools.assert_not_called()

    # Aceita os dois nomes da opção de repetição e rejeita o uso com arquivos.
    def test_add_repeat_flags(self):
        parser = build_add_parser()
        self.assertFalse(parser.parse_args([]).repeat)
        for repeat in ("-re", "--repeat"):
            with self.subTest(repeat=repeat):
                self.assertTrue(parser.parse_args([repeat]).repeat)
                for file in ("-f", "--file"):
                    with patch("sys.stderr", new_callable=io.StringIO) as errors:
                        with self.assertRaises(SystemExit) as error:
                            parser.parse_args([repeat, file, "lista.csv"])
                    self.assertEqual(error.exception.code, 2)
                    self.assertIn("não pode ser usado com", errors.getvalue())

    # Verifica aliases e conflitos nas flags com prefixos compartilhados.
    def test_flags(self):
        parser = build_parser()
        for short, long, field in (("-v", "--validate", "validate"), ("-r", "--resume", "resume")):
            self.assertEqual(getattr(parser.parse_args([short, "test.csv"]), field), Path("test.csv"))
            self.assertEqual(getattr(parser.parse_args([long, "test.csv"]), field), Path("test.csv"))
        self.assertTrue(parser.parse_args(["-dg"]).diagnose)
        args = parser.parse_args(["-v", "test.csv", "-de", "audio", "-y"])
        self.assertEqual(args.destination, Path("audio"))
        self.assertTrue(args.yes)
        with patch("sys.stderr", new_callable=io.StringIO) as output:
            with self.assertRaises(SystemExit) as error:
                parser.parse_args(["-dg", "-v", "test.csv"])
            self.assertEqual(error.exception.code, 2)
            self.assertIn("argumentos inválidos", output.getvalue())

    # Garante que validar não exige ferramentas de download instaladas.
    def test_validation_without_external_tools(self):
        with patch("remessa_musicas.processing.media.check_tools") as tools:
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "lista.txt"
                path.write_text("Álbum | https://youtu.be/Example0001\n", encoding="utf-8")
                self.assertEqual(main(["-v", "exemplos/remessa.csv"]), 0)
                self.assertEqual(main(["-v", str(path)]), 0)
                path.write_text("Álbum | endereço inválido\n", encoding="utf-8")
                self.assertEqual(main(["-v", str(path)]), 2)
            tools.assert_not_called()


class ManifestTests(unittest.TestCase):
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

    # Rejeita caminhos inseguros em álbuns importados.
    def test_rejects_path_traversal(self):
        with self.assertRaisesRegex(ValueError, "nome/pasta inseguro"):
            manifest_from_rows([("../fora", "Teste", "https://youtu.be/Example0001")])

    # Confirma que faixas com o mesmo nome em álbuns diferentes recebem chaves distintas.
    def test_two_albums_allow_same_song_name_and_have_distinct_keys(self):
        url = "https://youtu.be/Example0001"
        manifest = manifest_from_rows([("Álbum 1", "Faixa", url), ("Álbum 2", "Faixa", url)])
        self.assertEqual(manifest["albums"], ["Álbum 1", "Álbum 2"])
        self.assertEqual(len({song["key"] for song in manifest["songs"]}), 2)


class ExecutionTests(unittest.IsolatedAsyncioTestCase):
    # Mantém arquivos persistidos no diretório temporário de cada teste.
    def setUp(self):
        self.test_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app_state = self.test_root / "state" / "musicdownloads"
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.app_state.parent)}))

    # Protege os áudios de uma limpeza futura ao rejeitar destinos dentro do estado.
    async def test_audio_destination_cannot_overlap_app_state(self):
        for destination, album in ((self.app_state / "audio", "Álbum"),
                                   (self.app_state.parent, self.app_state.name)):
            with self.subTest(destination=destination, album=album):
                manifest = manifest_from_rows([(album, "Faixa", "https://youtu.be/Example0001")])
                with self.assertRaisesRegex(ValueError, "destino de áudio fora do diretório de estado"):
                    await execute(manifest, destination, False, self.app_state / "logs")
        self.assertFalse(self.app_state.exists())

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

    # Separa dados estruturados da saída humana e adiciona cada execução ao log.
    async def test_subprocess_log_keeps_readable_records_and_preserves_stdout(self):
        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryFile() as output:
            log = Path(temp) / "execucao.log"
            capture = (
                "import sys; print('{\"entries\": []}'); "
                "print('\\x1b[33mAtenção\\x1b[0m', file=sys.stderr)"
            )
            await process([sys.executable, "-c", capture], log, stdout=output)
            output.seek(0)
            self.assertEqual(json.load(output), {"entries": []})

            failed = "import sys; print('\\x1b[31mFalhou\\x1b[0m', file=sys.stderr); sys.exit(7)"
            with self.assertRaisesRegex(RuntimeError, "código 7"):
                await process([sys.executable, "-c", failed], log)
            report = log.read_text(encoding="utf-8")
            self.assertNotIn("\x1b", report)
            self.assertNotIn('{"entries": []}', report)
            self.assertEqual(report.count("Ferramenta:"), 2)
            self.assertEqual(report.count("Saída da ferramenta:"), 2)
            self.assertLess(report.index("Atenção"), report.index("Resultado: concluído"))
            self.assertLess(report.index("Resultado: concluído"), report.index("Falhou"))
            self.assertLess(report.index("Falhou"), report.index("Resultado: falhou (código 7)"))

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
            default_queue = self.app_state / "retomada.json"
            source = root / "lista.txt"
            source.write_text("Álbum | Um | https://youtu.be/OneVideo001\nÁlbum | Dois | https://youtu.be/TwoVideo001\n", encoding="utf-8")
            manifest = read_song_list(source)

            # Simula uma falha de conexão que deve permanecer na fila de retomada.
            async def fail(song, *args, **kwargs):
                return {"status": "falhou", "error": "sem conexão", "repair_link": True}

            with patch("remessa_musicas.processing.pipeline.run_song", fail), patch("pathlib.Path.cwd", return_value=root):
                self.assertFalse(await execute(manifest, root / "audio", False, self.app_state / "logs"))
            self.assertEqual(len(json.loads(default_queue.read_text())["items"]), 2)
            self.assertFalse((root / "downloads").exists())

            # Cria o áudio e confirma a conclusão da faixa retomada.
            async def succeed(song, manifest, destination, *args, **kwargs):
                folder = destination / song["album"]
                folder.mkdir(exist_ok=True)
                (folder / (song["name"] + ".mp3")).write_bytes(b"audio")
                return {"status": "concluido", "album": song["album"], "file": song["name"] + ".mp3"}

            # main executa seu próprio loop; roda em thread para testar o comando real.
            other_directory = root / "outro-diretorio"
            other_directory.mkdir()
            with patch("remessa_musicas.processing.pipeline.run_song", succeed), patch("remessa_musicas.processing.media.check_tools", return_value=True), patch("pathlib.Path.cwd", return_value=other_directory):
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
            self.assertFalse((other_directory / "downloads").exists())


if __name__ == "__main__":
    unittest.main()
