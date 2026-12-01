#!/usr/bin/env bash
set -euo pipefail

CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if ! command -v pipx >/dev/null 2>&1; then
    printf 'pipx não encontrado. No Ubuntu, instale com: sudo apt install pipx\n' >&2
    exit 1
fi

if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
    printf 'Há alterações locais em arquivos versionados. Salve-as antes de atualizar.\n' >&2
    exit 1
fi

printf 'Atualizando o checkout a partir da branch remota configurada...\n'
git pull --ff-only

printf 'Instalando a versão atual do aplicativo com pipx...\n'
pipx install --force --include-deps .

printf 'Atualização concluída. Confira a instalação com: musics -dg\n'
