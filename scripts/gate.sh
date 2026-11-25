#!/usr/bin/env bash
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta de commit: lint, formato y pruebas determinísticas sin red. --full añade lo periódico
# (todos los trozos aleatorios, todos los temas y menús). TDB_GATE_WORKERS ajusta los trabajadores (8).
set -euo pipefail
cd "$(dirname "$0")/.."
FULL=0
if [[ "${1:-}" == "--full" ]]; then FULL=1; export TDB_GATE_FULL=1; fi
uv run ruff check .
uv run ruff format --check .
# Prioridad baja y pocos trabajadores: Textual satura cada núcleo y congelaba el escritorio.
WORKERS="${TDB_GATE_WORKERS:-8}"
nice -n 15 uv run pytest -q -n "$WORKERS"
if [[ $FULL -eq 1 ]]; then
  # Rendimiento y responsividad con reloj real: solos, sin competir con otros trabajadores.
  uv run pytest -q -m timing -o addopts="--disable-socket"
fi
