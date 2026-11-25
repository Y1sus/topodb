#!/usr/bin/env bash
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Corrida nocturna: puerta completa y evals con servidores reales (5000 sentencias). Lo programas tú.
set -euo pipefail
cd "$(dirname "$0")/.."
LOG="${TDB_NIGHTLY_LOG:-$HOME/.local/state/tdb/nightly.log}"
mkdir -p "$(dirname "$LOG")"
{
  echo "== $(date -Is) puerta completa"
  scripts/gate.sh --full
  scripts/install_check.sh
  echo "== $(date -Is) evals con Docker (--full)"
  scripts/evals/run_evals.sh --full
  echo "== $(date -Is) listo"
} >>"$LOG" 2>&1 || { echo "== $(date -Is) FALLÓ (ver arriba)" >>"$LOG"; exit 1; }
