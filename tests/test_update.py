from contextlib import chdir
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from remessa_musicas.cli import main
from remessa_musicas.processing.update import find_update_script


class CloneDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "home"
        self.home.mkdir()
        self.enterContext(chdir(self.home))
        self.enterContext(patch("pathlib.Path.home", return_value=self.home))
        self.package = self.enterContext(patch("importlib.metadata.distribution")).return_value
        self.package.read_text.return_value = None

    def clone(self, directory):
        directory.mkdir(parents=True)
        subprocess.run(["git", "init", "--quiet", str(directory)], check=True)
        (directory / "pyproject.toml").write_text('[project]\nname = "remessa-musicas"\n')
        script = directory / "atualizar.sh"
        script.touch()
        return script

    def test_finds_renamed_clone_on_another_disk_after_move(self):
        original = self.home / "original"
        self.clone(original)
        self.package.read_text.return_value = json.dumps({"url": original.as_uri()})
        moved = self.root / "disco externo" / "músicas"
        moved.parent.mkdir()
        original.rename(moved)
        self.clone(self.home / "outro")
        (self.home / "outro" / "pyproject.toml").write_text('[project]\nname = "outro"\n')
        self.assertEqual(find_update_script(self.root), moved / "atualizar.sh")

    def test_install_path_and_current_clone_resolve_ambiguity(self):
        first = self.clone(self.home / "clone A")
        second = self.clone(self.home / "clone B")
        with self.assertRaisesRegex(ValueError, "Vários clones"):
            find_update_script(self.root)
        self.package.read_text.return_value = json.dumps({"url": first.parent.as_uri()})
        self.assertEqual(find_update_script(self.root), first)
        nested = second.parent / "subpasta"
        nested.mkdir()
        with chdir(nested):
            self.assertEqual(find_update_script(self.root), second)

    def test_lone_script_is_ignored(self):
        (self.home / "atualizar.sh").touch()
        with self.assertRaisesRegex(FileNotFoundError, "Clone do MusicDownloads"):
            find_update_script(self.root)


class UpdateCommandTests(unittest.TestCase):
    # Confere se o comando encaminha a opção de detalhes apenas quando solicitada.
    def test_forwards_details_to_bash(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            script = home / "Programas" / "MusicDownloads" / "atualizar.sh"
            script.parent.mkdir(parents=True)
            script.touch()

            for flags, interactive in (([], False), (["--details"], True)):
                with (
                    self.subTest(flags=flags),
                    patch("remessa_musicas.cli.find_update_script", return_value=script),
                    patch.object(sys.stderr, "isatty", return_value=interactive),
                    patch("remessa_musicas.cli.subprocess.run",
                          return_value=subprocess.CompletedProcess([], 7)) as run,
                ):
                    self.assertEqual(main(["update", *flags]), 7)
                    run.assert_called_once_with(["bash", str(script), *flags], check=False)


class UpdateScriptTests(unittest.TestCase):
    # Prepara Git e pipx simulados em um clone temporário para testar o Bash.
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.clone = self.directory / "disco externo" / "meu clone"
        self.clone.mkdir(parents=True)
        self.script = self.clone / "atualizar.sh"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "atualizar.sh", self.script)

        subprocess.run(["git", "init", "--quiet", str(self.clone)], check=True)
        (self.clone / "pyproject.toml").write_text('[project]\nname = "remessa-musicas"\n')

        self.bin = self.directory / "bin"
        self.bin.mkdir()
        git = self.bin / "git"
        git.write_text(
            "#!/usr/bin/env bash\n"
            "case \"$*\" in\n"
            "    'status --porcelain --untracked-files=no') exit 0 ;;\n"
            "    'pull --ff-only') printf '%s\\n' 'Saída do Git'; exit \"$UPDATE_TEST_GIT_CODE\" ;;\n"
            "    *) exit 99 ;;\n"
            "esac\n",
            encoding="utf-8",
        )
        pipx = self.bin / "pipx"
        pipx.write_text(
            "#!/usr/bin/env bash\n"
            "[[ \"$*\" == 'install --force --include-deps .' ]] || exit 99\n"
            "[[ -f atualizar.sh ]] || exit 99\n"
            "printf '%s\\n' 'Saída do pipx' >&2\n"
            "exit \"$UPDATE_TEST_PIPX_CODE\"\n",
            encoding="utf-8",
        )
        for binary in (git, pipx):
            binary.chmod(0o755)

    # Aponta o atualizador para executáveis simulados e define o resultado de cada etapa.
    def update_env(self, git_code=0, pipx_code=0):
        env = {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "TERM": "xterm",
            "UPDATE_TEST_GIT_CODE": str(git_code),
            "UPDATE_TEST_PIPX_CODE": str(pipx_code),
        }
        env.pop("MUSICS_UPDATE_PROGRESS", None)
        return env

    # Executa o atualizador de fora do clone com a saída redirecionada.
    def run_script(self, *flags, git_code=0, pipx_code=0, progress=False):
        env = self.update_env(git_code, pipx_code)
        if progress:
            env["MUSICS_UPDATE_PROGRESS"] = "1"
        return subprocess.run(
            ["bash", str(self.script), *flags],
            cwd=self.directory, env=env, capture_output=True, text=True, timeout=10,
        )

    # Executa a CLI com um terminal simulado e captura as duas saídas.
    def run_interactive(self, *, no_color=False, git_code=0):
        env = self.update_env(git_code)
        env["COLUMNS"] = "90"
        env.pop("NO_COLOR", None)
        if no_color:
            env["NO_COLOR"] = "1"
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            patch.dict(os.environ, env, clear=True),
            chdir(self.directory),
            patch("pathlib.Path.home", return_value=self.directory),
            patch("remessa_musicas.processing.update._installed_clone", return_value=None),
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
            patch.object(stderr, "isatty", return_value=True),
        ):
            code = main(["update"])
        return code, stdout.getvalue(), stderr.getvalue()

    # Verifica que uma atualização comum mostra apenas a confirmação final.
    def test_success_hides_command_output_by_default(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertIn("Atualização concluída", result.stdout)
        self.assertEqual(result.stderr, "")

    # Verifica que o modo detalhado revela as saídas do Git e do pipx.
    def test_details_shows_command_output(self):
        result = self.run_script("--details")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = result.stdout + result.stderr
        self.assertIn("Saída do Git", output)
        self.assertIn("Saída do pipx", output)
        self.assertIn("Atualização concluída", output)

    # Confere se o script sinaliza o término do Git quando a CLI controla a barra.
    def test_reports_git_completion_only_when_git_succeeds(self):
        result = self.run_script(progress=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("musics-update:git", result.stdout.splitlines())
        self.assertNotIn("Saída do Git", result.stdout + result.stderr)
        self.assertNotIn("Saída do pipx", result.stdout + result.stderr)

        result = self.run_script(progress=True, git_code=37)
        self.assertEqual(result.returncode, 37, result.stdout + result.stderr)
        self.assertNotIn("musics-update:git", result.stdout + result.stderr)

    # Confere a barra até a conclusão e verifica se ela respeita NO_COLOR.
    def test_interactive_update_shows_shared_progress(self):
        for no_color in (False, True):
            with self.subTest(no_color=no_color):
                code, stdout, stderr = self.run_interactive(no_color=no_color)
                self.assertEqual(code, 0, stdout + stderr)
                self.assertIn("0% 0/2 | Git", stderr)
                self.assertIn("100% 2/2 | Atualizado", stderr)
                self.assertIn("\x1b[?25h", stderr)
                self.assertEqual("\x1b[35m" in stderr, not no_color)
                self.assertNotIn("musics-update:git", stdout + stderr)
                self.assertNotIn("Saída do Git", stdout + stderr)

    # Garante que uma falha restaure o cursor e mantenha os detalhes do diagnóstico.
    def test_interactive_update_reveals_error_output(self):
        code, stdout, stderr = self.run_interactive(git_code=37)
        self.assertEqual(code, 37, stdout + stderr)
        self.assertIn("\x1b[?25h", stderr)
        self.assertIn("Saída do Git", stderr)
        self.assertNotIn("100%", stderr)
        self.assertNotIn("Saída do pipx", stdout + stderr)

    # Confere a saída de diagnóstico e o código de retorno de cada etapa que falhar.
    def test_failure_reveals_command_output_and_keeps_exit_code(self):
        for git_code, pipx_code in ((37, 0), (0, 23)):
            with self.subTest(git_code=git_code, pipx_code=pipx_code):
                result = self.run_script(git_code=git_code, pipx_code=pipx_code)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, git_code or pipx_code, output)
                self.assertIn("Saída do Git", output)
                if git_code:
                    self.assertNotIn("Saída do pipx", output)
                else:
                    self.assertIn("Saída do pipx", output)
                self.assertNotIn("Atualização concluída", output)
