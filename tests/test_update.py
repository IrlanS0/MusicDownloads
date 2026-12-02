import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from remessa_musicas.cli import main


class UpdateCommandTests(unittest.TestCase):
    # Confere se o comando encaminha a opção de detalhes apenas quando solicitada.
    def test_forwards_details_to_bash(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            script = home / "Programas" / "MusicDownloads" / "atualizar.sh"
            script.parent.mkdir(parents=True)
            script.touch()

            for flags in ([], ["--details"]):
                with (
                    self.subTest(flags=flags),
                    patch("pathlib.Path.home", return_value=home),
                    patch("remessa_musicas.cli.subprocess.run",
                          return_value=subprocess.CompletedProcess([], 7)) as run,
                ):
                    self.assertEqual(main(["update", *flags]), 7)
                    run.assert_called_once_with(["bash", str(script), *flags], check=False)


class UpdateScriptTests(unittest.TestCase):
    # Prepara Git e pipx simulados em um clone temporário para testar o Bash.
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.clone = self.directory / "clone"
        self.clone.mkdir()
        self.script = self.clone / "atualizar.sh"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "atualizar.sh", self.script)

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

    # Executa o atualizador de fora do clone com a saída redirecionada.
    def run_script(self, *flags, git_code=0, pipx_code=0):
        env = {
            **os.environ,
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "TERM": "xterm",
            "UPDATE_TEST_GIT_CODE": str(git_code),
            "UPDATE_TEST_PIPX_CODE": str(pipx_code),
        }
        return subprocess.run(
            ["bash", str(self.script), *flags],
            cwd=self.directory, env=env, capture_output=True, text=True, timeout=10,
        )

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
