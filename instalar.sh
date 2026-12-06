#!/usr/bin/env bash
set -euo pipefail

if (( $# != 0 )); then
    printf 'Uso: %s\n' "${0##*/}" >&2
    exit 2
fi

CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -e .git ]]; then
    printf 'Execute o instalar.sh de um clone Git do MusicDownloads.\n' >&2
    exit 1
fi
if ! command -v pipx >/dev/null 2>&1; then
    printf 'pipx não encontrado. No Ubuntu, instale com: sudo apt install pipx\n' >&2
    exit 1
fi

pipx install --force --include-deps .
printf 'Instalação concluída. Confira com musics -dg e atualize com musics update.\n'
