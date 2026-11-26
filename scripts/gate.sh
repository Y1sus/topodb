#!/usr/bin/env bash
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta de commit: lint, formato y pruebas SOLO de lo que cambió (y de quien depende de ello).
# --all corre todas las pruebas rápidas; --full añade los trozos aleatorios y las de tiempo (push).
# TDB_GATE_WORKERS ajusta los trabajadores (8).
set -euo pipefail
cd "$(dirname "$0")/.."
MODE=changed
case "${1:-}" in
  --all) MODE=all ;;
  --full) MODE=all; export TDB_GATE_FULL=1 ;;
esac
uv run ruff check .
uv run ruff format --check .

# Quién depende de quién: un cambio en el servicio de la izquierda corre sus pruebas y las de la derecha.
declare -A DEPS=(
  [secrets]="secrets session" [config]="config session importer tui" [tunnel]="tunnel session"
  [driver]="driver session" [sqlparse]="sqlparse session" [mongoparse]="mongoparse session"
  [guard]="guard session" [history]="history session tui" [export]="export session tui"
  [schemadiff]="schemadiff tui" [completion]="completion tui" [session]="session tui"
  [tui]="tui" [importer]="importer" [vimedit]="vimedit tui"
)

targets=()
if [[ $MODE == "changed" ]]; then
  files="$({ git diff --cached --name-only; git diff --name-only; git ls-files --others --exclude-standard; } 2>/dev/null | sort -u)"
  all=0
  declare -A want=()
  while IFS= read -r f; do
    [[ -z "$f" ]] && continue
    case "$f" in
      contracts/*|pyproject.toml|uv.lock|scripts/gate.sh|.pre-commit-config.yaml) all=1 ;;
      services/*/*) svc="${f#services/}"; svc="${svc%%/*}"
        for d in ${DEPS[$svc]:-$svc}; do want[$d]=1; done ;;
      scripts/evals/pipeline/*) targets+=("scripts/evals/pipeline") ;;
    esac
  done <<<"$files"
  if [[ $all -eq 1 ]]; then MODE=all; else
    for d in "${!want[@]}"; do targets+=("services/$d"); done
    if [[ ${#targets[@]} -eq 0 ]]; then echo ">> gate: sin cambios con pruebas; solo lint"; exit 0; fi
    echo ">> gate: pruebas de ${targets[*]}"
  fi
fi

# Prioridad baja y pocos trabajadores: Textual satura cada núcleo y congelaba el escritorio.
WORKERS="${TDB_GATE_WORKERS:-8}"
nice -n 15 uv run pytest -q -n "$WORKERS" "${targets[@]}"
if [[ "${TDB_GATE_FULL:-}" == "1" ]]; then
  # Rendimiento y responsividad con reloj real: solos, sin competir con otros trabajadores.
  uv run pytest -q -m timing -o addopts="--disable-socket"
fi
