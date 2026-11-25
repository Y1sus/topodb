#!/usr/bin/env bash
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Lanza la tui desde cualquier directorio: ./services/tui/run.sh [--config-dir DIR].
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHONPATH="$repo/services/tui/src" exec uv run --project "$repo" python -m tdb_tui "$@"
