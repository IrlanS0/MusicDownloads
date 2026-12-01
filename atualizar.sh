#!/usr/bin/env bash
set -euo pipefail

# Preserva o caminho usado pelas instalações anteriores.
exec bash "$(dirname -- "${BASH_SOURCE[0]}")/scripts/atualizar.sh" "$@"
