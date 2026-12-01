#!/usr/bin/env bash
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Levanta el entorno Docker de evals (proyecto tdb-evals), corre los evals de integración y limpia.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PROJECT="tdb-evals"
COMPOSE_FILE="$HERE/docker-compose.yml"
RESULTS="$HERE/results.jsonl"
KEEP=0
PURGE=0
FULL=0
MODE=smoke
SERIAL=0
MONGO_ONLY=0
PYTEST_ARGS=()
PATHS=()

usage() {
  cat <<USAGE
Uso: scripts/evals/run_evals.sh [--smoke|--changed|--all|--full] [--keep] [--purge-images] [--quick] [--serial] [--only tunnel|driver|session|e2e|mongo] [-- args de pytest]
  --smoke         (por defecto, ~3 a 4 min) un caso representativo por área y por motor
  --changed       solo los evals de los servicios con cambios en git (sin cambios relevantes: no corre nada)
  --all           todos los evals con 500 sentencias por script (cierre de fase, ~10 a 17 min)
  --keep          no baja el entorno ni borra llaves (depuración); imprime cómo limpiar
  --purge-images  al terminar borra también las imágenes locales tdb-evals-*
  --quick         scripts de 200 sentencias en lugar de 500 (por defecto)
  --full          todo, con scripts de 5000 sentencias (antes de un deploy y corrida nocturna)
  --serial        un solo proceso de pytest, sin paralelismo (depuración)
  --only X        solo tunnel, driver, session, e2e o mongo (repetible; mongo = todo lo de MongoDB)
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep) KEEP=1 ;;
    --purge-images) PURGE=1 ;;
    --quick) export TDB_EVAL_SCRIPT_STATEMENTS=200 ;;
    --full) FULL=1; MODE=all ;;
    --all) MODE=all ;;
    --smoke) MODE=smoke ;;
    --changed) MODE=changed ;;
    --serial) SERIAL=1 ;;
    --only)
      shift
      case "${1:-}" in
        tunnel) PATHS+=("services/tunnel/evals/integration") ;;
        driver) PATHS+=("services/driver/evals/integration") ;;
        session) PATHS+=("services/session/evals/integration") ;;
        e2e) PATHS+=("scripts/evals/e2e") ;;
        mongo)
          MONGO_ONLY=1
          PATHS+=("services/driver/evals/integration" "services/session/evals/integration" "scripts/evals/e2e") ;;
        *) usage; exit 2 ;;
      esac ;;
    -h|--help) usage; exit 0 ;;
    --) shift; PYTEST_ARGS=("$@"); break ;;
    *) usage; exit 2 ;;
  esac
  shift
done
# Humo: un caso por área y por motor. Los nombres son fragmentos de prueba (-k).
SMOKE_K="test_select_exact_result or test_read_only_fails_writes_on_the_server or test_multi_statement_is_rejected or test_cancel_kills_server_query or test_schema_snapshot_exact or test_session_cancel_long_query or test_session_runs_multi_statement_script_over_ssh or test_ssh_tunnel_reaches_db or test_phase5_history_records_every_attempt_once or test_phase5_rotated_stored_password or test_table_meta_info_vs_server or test_table_meta_select_and_count or test_lexical_oracle or test_mongo_lexical_oracle or test_conexion_y_listados or test_mongo_session_paged_find or test_tui_exit_open_connection_execute_and_see_table or test_tui_exit_production_guard or test_tui_phase5_history_by_ui or test_tui_table_open_data_filters_pages_export or test_tui_table_tree_loads_real_schema or test_tui_mongo_connect_tree_f5_f8 or test_tui_exec_feedback_error_mark or test_tls_auth_smoke or test_tui_flows_grid_edit or test_tui_flows_grid_copy or test_tui_flows_console_db or test_tui_flows_restore or test_tui_flows_warnings or test_driver_interval_text or test_tui_flows_literal_cells or test_driver_server_text or test_tui_flows_server_text or (test_session_prepared and mysql)"
changed_k() {
  local files frag=() f
  files="$(cd "$ROOT" && { git diff --name-only HEAD; git diff --name-only --cached; git ls-files --others --exclude-standard; } 2>/dev/null | sort -u)"
  while IFS= read -r f; do
    case "$f" in
      services/tunnel/*) frag+=("tunnel") ;;
      services/driver/*) frag+=("driver") ;;
      services/session/*) frag+=("session or phase5 or test_tui_exit") ;;
      services/guard/*|services/sqlparse/*) frag+=("lexical_oracle or test_driver_safety or test_session_prepared") ;;
      services/mongoparse/*) frag+=("mongo_oracle or mongo_lexical") ;;
      services/history/*|services/export/*|services/schemadiff/*|services/completion/*) frag+=("phase5") ;;
      services/tui/*) frag+=("test_tui") ;;
      services/vimedit/*) frag+=("test_tui_flows_vim") ;;
      contracts/*|services/config/*|services/secrets/*|services/importer/*) frag+=("test_session_eval or test_select_exact_result") ;;
      scripts/evals/*) frag+=("SMOKE") ;;
    esac
  done <<<"$files"
  if [[ ${#frag[@]} -eq 0 ]]; then echo ""; return; fi
  local x
  printf '%s\n' "${frag[@]}" | sort -u | while IFS= read -r x; do
    if [[ "$x" == "SMOKE" ]]; then printf '(%s)\n' "$SMOKE_K"; else printf '(%s)\n' "$x"; fi
  done | paste -sd'|' | sed 's/|/ or /g'
}
if [[ $MODE == "smoke" ]]; then
  USER_K_MODE="$SMOKE_K"
elif [[ $MODE == "changed" ]]; then
  USER_K_MODE="$(changed_k)"
  if [[ -z "$USER_K_MODE" ]]; then echo ">> --changed: ningún servicio con evals reales cambió; nada que correr"; exit 0; fi
  echo ">> --changed: $USER_K_MODE"
else
  USER_K_MODE=""
fi
if [[ $FULL -eq 1 ]]; then
  unset TDB_EVAL_SCRIPT_STATEMENTS
else
  export TDB_EVAL_SCRIPT_STATEMENTS="${TDB_EVAL_SCRIPT_STATEMENTS:-500}"
fi
if [[ ${#PATHS[@]} -eq 0 ]]; then
  PATHS=("services/tunnel/evals/integration" "services/driver/evals/integration" "services/session/evals/integration" "scripts/evals/e2e")
fi

for bin in docker ssh ssh-keygen openssl uv python3; do
  command -v "$bin" >/dev/null || { echo "falta '$bin' en el PATH" >&2; exit 2; }
done

WORK="$(mktemp -d "${TMPDIR:-/tmp}/tdb-evals.XXXXXX")"
SERVER_DIR="$WORK/server"
CLIENT_DIR="$WORK/client"
REPORT="$WORK/report.json"
mkdir -p "$SERVER_DIR" "$CLIENT_DIR"
chmod 755 "$SERVER_DIR"
chmod 700 "$CLIENT_DIR"

compose() { docker compose -p "$PROJECT" -f "$COMPOSE_FILE" "$@"; }

cleanup() {
  local rc=$?
  trap - EXIT
  if [[ $KEEP -eq 1 ]]; then
    echo "--keep: entorno vivo. Llaves y config en $WORK" >&2
    echo "  limpiar: docker compose -p $PROJECT -f $COMPOSE_FILE down -v --remove-orphans && rm -rf $WORK" >&2
  else
    compose down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$WORK"
    if [[ $PURGE -eq 1 ]]; then
      docker rmi tdb-evals-sshd:1 tdb-evals-socks:1 >/dev/null 2>&1 || true
    fi
  fi
  exit "$rc"
}
trap cleanup EXIT

free_port() {
  python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'
}

# Llaves: efímeras, nunca fuera de $WORK.
ssh-keygen -q -t ed25519 -N "" -C tdb-evals-host -f "$SERVER_DIR/ssh_host_ed25519_key"
ssh-keygen -q -t ed25519 -N "" -C tdb-evals-plain -f "$CLIENT_DIR/id_plain"
PASSPHRASE="$(python3 -c 'import secrets; print(secrets.token_hex(12))')"
ssh-keygen -q -t ed25519 -N "$PASSPHRASE" -C tdb-evals-enc -f "$CLIENT_DIR/id_enc"
cat "$CLIENT_DIR/id_plain.pub" "$CLIENT_DIR/id_enc.pub" >"$SERVER_DIR/authorized_keys"
chmod 644 "$SERVER_DIR/authorized_keys" "$SERVER_DIR/ssh_host_ed25519_key.pub"
chmod 600 "$SERVER_DIR/ssh_host_ed25519_key" "$CLIENT_DIR/id_plain" "$CLIENT_DIR/id_enc"

# ssh aislado: ni known_hosts, ni config, ni agente del usuario.
cat >"$CLIENT_DIR/ssh_config" <<CFG
Host *
  UserKnownHostsFile $CLIENT_DIR/known_hosts
  GlobalKnownHostsFile /dev/null
  IdentityAgent none
  IdentitiesOnly yes
  PasswordAuthentication no
  LogLevel ERROR

# Salto del jump host: ssh no hereda -i ni accept-new en el hop intermedio (hallazgo documentado).
Host localhost
  IdentityFile $CLIENT_DIR/id_plain
  StrictHostKeyChecking accept-new
  BatchMode yes
CFG
printf '#!/bin/sh\nexec ssh -F %s "$@"\n' "$CLIENT_DIR/ssh_config" >"$CLIENT_DIR/ssh"
chmod 755 "$CLIENT_DIR/ssh"

export TDB_EVAL_SERVER_DIR="$SERVER_DIR"
export TDB_EVAL_BASTION_PORT="$(free_port)"
export TDB_EVAL_SOCKS_PORT="$(free_port)"
export TDB_EVAL_TOXI_PORT="$(free_port)"
export TDB_EVAL_MONGO_PORT="$(free_port)"
export TDB_EVAL_SOCKS_AUTH_PORT="$(free_port)"
export TDB_EVAL_MYSQL_TLS_PORT="$(free_port)"
export TDB_EVAL_MARIADB_TLS_PORT="$(free_port)"
export TDB_EVAL_POSTGRES_TLS_PORT="$(free_port)"
export TDB_EVAL_MONGO_TLS_PORT="$(free_port)"
# PKI efímera de los evals TLS (contrato v6) y contraseña aleatoria del proxy SOCKS5 con autenticación.
# shellcheck source=scripts/evals/tls_pki.sh
source "$HERE/tls_pki.sh"
export TDB_EVAL_TLS_DIR="$WORK/tls-server"
export TDB_EVAL_TLS_CLIENT_DIR="$CLIENT_DIR/tls"
make_tls_pki "$TDB_EVAL_TLS_DIR" "$TDB_EVAL_TLS_CLIENT_DIR" "$WORK/pki-private"
export TDB_EVAL_PROXY_PASSWORD="$(python3 -c 'import secrets; print("px" + secrets.token_hex(10))')"
# El historial de los evals nunca toca ~/.local/share/tdb.
export TDB_DATA_DIR="$WORK/data"
mkdir -p "$TDB_DATA_DIR"

export TDB_EVAL_HOST="127.0.0.1"
export TDB_EVAL_CLIENT_DIR="$CLIENT_DIR"
export TDB_SSH_CONFIG="$CLIENT_DIR/ssh_config"
export TDB_EVAL_KEY_PASSPHRASE="$PASSPHRASE"
export TDB_EVAL_COMPOSE_PROJECT="$PROJECT"
export TDB_EVAL_COMPOSE_FILE="$COMPOSE_FILE"
export TDB_EVAL_NETWORK="tdb-evals-net"
export TDB_EVAL_REPORT="$REPORT"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"

echo ">> levantando proyecto compose '$PROJECT'"
compose up -d --build --wait --wait-timeout 300

echo ">> corriendo evals: ${PATHS[*]} (sentencias por script: ${TDB_EVAL_SCRIPT_STATEMENTS:-5000})"
cd "$ROOT"
# Los toxics de toxiproxy no sobreviven a un compose nuevo; se limpian una sola vez aquí.
curl -fsS -X POST "http://127.0.0.1:${TDB_EVAL_TOXI_PORT}/reset" >/dev/null 2>&1 || true
PYTEST_BASE=(uv run pytest --force-enable-socket -o addopts="" --timeout=300 -p tdb_evals_plugin -ra -q)

# Un -k del usuario se combina con el de cada grupo (pytest solo respeta el último -k).
USER_K=""
EXTRA=()
args=(${PYTEST_ARGS[@]+"${PYTEST_ARGS[@]}"})
for ((i = 0; i < ${#args[@]}; i++)); do
  if [[ "${args[$i]}" == "-k" ]]; then USER_K="${args[$((i + 1))]}"; i=$((i + 1)); else EXTRA+=("${args[$i]}"); fi
done
if [[ -n "$USER_K_MODE" ]]; then USER_K="($USER_K_MODE)${USER_K:+ and ($USER_K)}"; fi
if [[ $MONGO_ONLY -eq 1 ]]; then USER_K="${USER_K:+($USER_K) and }mongo"; fi
group_expr() { if [[ -n "$USER_K" ]]; then echo "($USER_K) and ($1)"; else echo "$1"; fi; }

set +e
if [[ $SERIAL -eq 1 ]]; then
  "${PYTEST_BASE[@]}" -m eval ${USER_K:+-k "$USER_K"} "${PATHS[@]}" "${EXTRA[@]}"
  RC=$?
  REPORTS="$REPORT"
else
  # Fase A: un proceso de pytest por motor, en paralelo (cada motor tiene su toxiproxy y sus tablas).
  echo ">> fase A: mysql, mariadb, postgresql, mongo y el resto, en paralelo"
  # MongoDB se selecciona por la palabra 'mongo' (archivo o id): 'mongodb' dejaría fuera test_driver_mongo_eval.
  NAMES=(mysql mariadb postgresql mongo misc)
  EXPRS=(
    "mysql and not mariadb and not postgresql and not mongo"
    "mariadb and not mysql and not postgresql and not mongo"
    "postgresql and not mysql and not mariadb and not mongo"
    "mongo and not mysql and not mariadb and not postgresql"
    "not mysql and not mariadb and not postgresql and not mongo"
  )
  PIDS=()
  for idx in "${!NAMES[@]}"; do
    TDB_EVAL_REPORT="$REPORT.${NAMES[$idx]}" "${PYTEST_BASE[@]}" -m "eval and not destructive and not timing" \
      -k "$(group_expr "${EXPRS[$idx]}")" "${PATHS[@]}" "${EXTRA[@]}" >"$WORK/log.${NAMES[$idx]}" 2>&1 &
    PIDS+=($!)
  done
  RC=0
  REPORTS=""
  for idx in "${!NAMES[@]}"; do
    wait "${PIDS[$idx]}"
    r=$?
    echo "---- ${NAMES[$idx]} (rc=$r)"
    cat "$WORK/log.${NAMES[$idx]}"
    # pytest sale con 5 si ninguna prueba coincide (p. ej. con --only o -k); no es un fallo.
    if [[ $r -ne 0 && $r -ne 5 ]]; then RC=$r; fi
    REPORTS="${REPORTS:+$REPORTS:}$REPORT.${NAMES[$idx]}"
  done
  # Fase B: en serie, los que matan el bastión o miden latencia de teclas (el ruido de otros procesos los falsea).
  echo ">> fase B (en serie: bastión y latencia de teclas)"
  TDB_EVAL_REPORT="$REPORT.destructive" "${PYTEST_BASE[@]}" -m "eval and (destructive or timing)" \
    ${USER_K:+-k "$USER_K"} "${PATHS[@]}" "${EXTRA[@]}"
  r=$?
  if [[ $r -ne 0 && $r -ne 5 ]]; then RC=$r; fi
  REPORTS="$REPORTS:$REPORT.destructive"
fi
set -e

python3 "$HERE/append_result.py" "$REPORTS" "$RESULTS" "$RC"
echo ">> resultado agregado a $RESULTS (rc=$RC)"
exit "$RC"
