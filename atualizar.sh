#!/usr/bin/env bash
set -euo pipefail

details=0
if [[ "${1:-}" == --details ]]; then
    details=1
    shift
fi
if (( $# != 0 )); then
    printf 'Uso: %s [--details]\n' "${0##*/}" >&2
    exit 2
fi

CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if ! command -v pipx >/dev/null 2>&1; then
    printf 'pipx não encontrado. No Ubuntu, instale com: sudo apt install pipx\n' >&2
    exit 1
fi

changes=$(git status --porcelain --untracked-files=no)
if [[ -n "$changes" ]]; then
    printf 'Há alterações locais em arquivos versionados. Salve-as antes de atualizar.\n' >&2
    exit 1
fi

# Atualiza o checkout e reinstala o aplicativo com as dependências.
run_update() {
    printf 'Atualizando o checkout a partir da branch remota configurada...\n'
    git pull --ff-only
    if [[ "${MUSICS_UPDATE_PROGRESS:-}" == 1 ]]; then
        printf 'musics-update:git\n' >&3
    fi

    printf 'Instalando a versão atual do aplicativo com pipx...\n'
    pipx install --force --include-deps .
}

# Anima uma linha do terminal enquanto a atualização está em andamento.
show_progress() {
    local frame
    while true; do
        for frame in '|' '/' '-' '\'; do
            printf '\r[%s] Atualizando o aplicativo...\033[K' "$frame" >&2
            sleep 0.1
        done
    done
}

# Encerra a animação, informa o resultado e remove o log temporário.
finish_update() {
    local status=$1
    if [[ -n "$spinner_pid" ]]; then
        kill "$spinner_pid" 2>/dev/null || true
        wait "$spinner_pid" 2>/dev/null || true
        printf '\r\033[K' >&2
    fi
    case "$status" in
        0) printf 'Atualização concluída.\n' ;;
        130|143) printf 'Atualização interrompida.\n' >&2 ;;
        *) cat -- "$update_log" >&2 ;;
    esac
    rm -f -- "$update_log"
}

if (( details )); then
    unset MUSICS_UPDATE_PROGRESS
    run_update
    printf 'Atualização concluída. Confira a instalação com: musics -dg\n'
    exit 0
fi

update_log=$(mktemp)
spinner_pid=
trap 'finish_update "$?"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
if [[ "${MUSICS_UPDATE_PROGRESS:-}" != 1 && -t 2 && "${TERM:-dumb}" != dumb ]]; then
    show_progress &
    spinner_pid=$!
fi
# Mantém a saída do terminal disponível para a limpeza após uma interrupção.
( run_update ) 3>&1 >"$update_log" 2>&1
