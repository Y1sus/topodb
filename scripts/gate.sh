#!/usr/bin/env bash
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta de commit: lint, formato y pruebas SOLO de lo que cambió (y de quien depende de ello).
# --all corre todas las pruebas rápidas; --full añade los trozos aleatorios y las de tiempo (push).
# TDB_GATE_WORKERS ajusta los trabajadores (8, o los núcleos si son menos).
# Debe correr en el bash 3.2 de macOS: sin arreglos asociativos ni expandir arreglos vacíos.
set -euo pipefail
cd "$(dirname "$0")/.."
MODE=changed
case "${1:-}" in
  --all) MODE=all ;;
  --full) MODE=all; export TDB_GATE_FULL=1 ;;
esac
uv run ruff check .
uv run ruff format --check .

# Quién depende de quién: un cambio en ese servicio corre sus pruebas y las de los que lo usan.
dependents() {
  case "$1" in
    secrets) echo "secrets session" ;;
    config) echo "config session importer tui" ;;
    tunnel) echo "tunnel session" ;;
    driver) echo "driver session" ;;
    sqlparse) echo "sqlparse session" ;;
    mongoparse) echo "mongoparse session" ;;
    guard) echo "guard session" ;;
    history) echo "history session tui" ;;
    export) echo "export session tui" ;;
    schemadiff) echo "schemadiff tui" ;;
    completion) echo "completion tui" ;;
    session) echo "session tui" ;;
    vimedit) echo "vimedit tui" ;;
    *) echo "$1" ;;
  esac
}

targets=()
if [[ $MODE == "changed" ]]; then
  files="$({ git diff --cached --name-only; git diff --name-only; git ls-files --others --exclude-standard; } 2>/dev/null | sort -u)"
  all=0
  want=""
  while IFS= read -r f; do
    [[ -z "$f" ]] && continue
    case "$f" in
      contracts/*|pyproject.toml|uv.lock|conftest.py|scripts/gate.sh|.pre-commit-config.yaml) all=1 ;;
      services/*/*) svc="${f#services/}"; svc="${svc%%/*}"
        want="$want $(dependents "$svc")" ;;
      scripts/evals/pipeline/*) targets+=("scripts/evals/pipeline") ;;
    esac
  done <<<"$files"
  if [[ $all -eq 1 ]]; then MODE=all; else
    for d in $(printf '%s\n' $want | sort -u); do targets+=("services/$d"); done
    if [[ ${#targets[@]} -eq 0 ]]; then echo ">> gate: sin cambios con pruebas; solo lint"; exit 0; fi
    echo ">> gate: pruebas de ${targets[*]}"
  fi
fi

# Prioridad baja y pocos trabajadores: Textual satura cada núcleo y congelaba el escritorio.
CORES="$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 8)"
WORKERS="${TDB_GATE_WORKERS:-$((CORES < 8 ? CORES : 8))}"
nice -n 15 uv run pytest -q -n "$WORKERS" ${targets[@]+"${targets[@]}"}
if [[ "${TDB_GATE_FULL:-}" == "1" ]]; then
  # Rendimiento y responsividad con reloj real: solos, sin competir con otros trabajadores.
  uv run pytest -q -m timing -o addopts="--disable-socket"
fi
