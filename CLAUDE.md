# CLAUDE.md (topodb)

Gestor de bases de datos en terminal (reemplazo de DataGrip). Plan completo: `docs/PLAN.md`. Léelo antes de tocar código.

## Stack
- Python 3.12+, Textual, keyring, TOML en `~/.config/tdb/`.
- Túneles con el `ssh` del sistema.
- Motores: MySQL 8, MariaDB, PostgreSQL. MongoDB en Fase 5.

## Estructura
Un servicio por carpeta en `services/<nombre>/` con `src/`, `tests/`, `evals/`, `README.md`. Comunicación solo por `contracts/`. Dos sesiones no deben editar el mismo servicio.

## Reglas del proyecto
- Fases 1 a 6 y 5b (MongoDB) cerradas. Trabajo nuevo: pedirlo a Jesús. No saltar fases.
- Política de pruebas (ágil, decidida por Jesús): lo indispensable por cambio. Un cambio lleva pocas pruebas dirigidas al comportamiento nuevo y su caso de error principal; nada de barridos aleatorios ni parametrizaciones masivas salvo en parsers, guard y contratos (seguridad). Evals reales con Docker: un solo caso corto por funcionalidad, dentro del humo. Se corre más solo si hay una regresión o al cerrar una fase.
- El guardia falla cerrado: si no puede clasificar una sentencia, aplica la acción más estricta.
- Nunca guardar ni loguear contraseñas.
- Encabezado en archivos nuevos: descripción breve en español, autor Jesús Montalvo, jmontalvo_m@outlook.com.
- Feedback visible al usuario en toda acción asíncrona (notificaciones de Textual).
- Para llamadas a LLM, usar Claude Code local, no APIs.
- Agentes y esperas: cada agente corre solo `uv run pytest -q services/<suyo>` y ruff de su carpeta (nunca la puerta completa ni `--all`); ninguna espera sin tope. Docker por defecto `scripts/evals/run_evals.sh` (humo, ~2 min) o `--changed` (solo los servicios tocados); la regresión completa (`--all`, 10 a 17 min) solo al cerrar una fase o cuando Jesús la pida, y nunca dos pasadas completas seguidas en un mismo brief; `--full` es de la corrida nocturna. Comandos largos se parten (`-k`, `--only`) o se esperan con un bucle acotado en primer plano; nunca `Monitor` ni `until` sin límite. Antes del reporte final se detiene todo lo dejado en segundo plano. Un solo agente usa el proyecto compose `tdb-evals` a la vez.
- Commit y push los hace Jesús. Dejar el stage listo y el mensaje en Conventional Commits, en español.

## Datos de referencia (DataGrip)
- Origen de importación: `~/DataGripProjects/datagrip-lion/.idea/dataSources.xml` y `dataSources.local.xml`, más `~/.config/JetBrains/*/options/sshConfigs.xml`. Las contraseñas NO están en los XML (`secret-storage` es `master_key`): se piden una vez y se guardan en el keyring. Los XML sí traen nombres, usuarios, hosts y rutas de llaves: no copiarlos a fixtures ni a commits; los fixtures del importer son sintéticos.
- 30 conexiones, grupos Local/Develop/Production.

## Estado
- Fase 1 cerrada: `contracts`, `secrets`, `config`, `tunnel` (ssh y proxy SOCKS5), `driver` y evals con Docker (`scripts/evals/run_evals.sh`, proyecto compose `tdb-evals`).
- Fase 2 cerrada: `sqlparse`, `guard`, `policies.toml`, driver con rechazo de multi-sentencia y `read_only`. Oráculo léxico con servidores reales en `scripts/evals/e2e/`.
- Fase 3 cerrada: `session` (única ruta al driver) y `tui` (Textual). Criterio de salida verificado con la tui real, sesión real y túnel ssh en los 3 motores (29 casos). Arranque: `./services/tui/run.sh`.
- Fase 4 cerrada: `importer` (ensayo en seco por defecto, `--apply` con `.bak`; 30 conexiones de DataGrip verificadas con `services/importer/evals/local_real.py`), `keymap.toml` en `config` y `tui`, y «Recordar en el llavero» (`session` guarda la contraseña solo tras conectar bien y usa el llavero del sistema por defecto).
- Pruebas por niveles. Commit: `scripts/gate.sh` corre ruff y SOLO las pruebas de los servicios cambiados y sus dependientes (`--all` todo lo rápido; antes ~10 150 pruebas; 8 trabajadores con `nice`, `TDB_GATE_WORKERS` lo cambia; muestrea trozos aleatorios 1/8, un tema oscuro y uno claro, y un subconjunto de menús). Push: `gate.sh --full` (todo, ~10 500 pruebas, más las de tiempo). Docker: `scripts/evals/run_evals.sh` (humo por defecto ~2,5 min con 88 pruebas; `--changed`; `--all` cierre de fase; `--full` nocturno). La tui es el 90 % del CPU de la puerta: toda prueba nueva de tui que sea parametrizada o aleatoria usa `gate_sample` de `tui_helpers`.
- Fase 5 cerrada: `history` (SQLite+FTS5, `f9`), `export` (csv/json/ndjson en streaming), `schemadiff`, `completion` (catálogo serializado en la tui), introspección en el driver, `EXPLAIN` (`f7`/`shift+f7`), contraseña rotada detectada en los 3 motores. Eval real de la tui: `scripts/evals/run_evals.sh --only e2e -- -k tui_phase5`.
- Fase 6 cerrada: wheel único `tdb` (hatchling, 16 paquetes), comandos `tdb` y `tdb-import`, `scripts/install_check.sh` (instalación limpia en 3.14 y 3.12), `.github/workflows/ci.yml` (Linux y Mac), `README.md` y `docs/USO.md`. `test_packaging.py` obliga a que todo paquete nuevo entre al wheel y a `pythonpath`.
- Fase 5b cerrada: `Engine.MONGODB` (contratos v5), `mongoparse` (parser estricto sin JavaScript), driver pymongo con intérprete propio, `session` despacha el análisis por motor, tui (EXPLAIN con `.explain()`, sin diff de esquema), `completion` mongo. Evals reales: `scripts/evals/run_evals.sh --only mongo` (oráculo léxico 0 violaciones). Export de colecciones heterogéneas: NDJSON y JSON llevan todas las claves; CSV falla con «columnas nuevas».
- Puerta: hook `pre-push` con `gate.sh --full`; `scripts/nightly.sh` lo programa Jesús.
- `ctrl+enter` verificado en kitty+tmux en Linux (requiere el `map` de `docs/terminal.md`); `cmd+enter` y Mac sin verificar. IPv6 literal, `-i`/`accept-new` en saltos y ssh huérfano resueltos. Fase 7 (paridad DataGrip): 7.1, 7.2 y 7.3 cerradas en código (evals reales en verde por trozo); contrato v6 (TLS, `auth_source`, proxy con autenticación, `RowChange`) verificado contra servidores reales (evals TLS).
- P1 a P6 de `docs/PROXIMO.md` hechos (buscador del árbol, ejecución visible, centro de notificaciones, sesión recordada, pestañas, cuadrícula editable, gestor de conexiones), contrato v7 (`warnings` del servidor), modo vim (`services/vimedit`) en editor, árbol y cuadrículas, y árbol ocultable.
- P8 (indicador del modo vim en el pie) y P7 (selección en cuadrículas, copia con formato, bloques no contiguos, suma y promedio, filtrar por selección) hechos, igual que lo que faltaba de P2b, P3 y P4: base por consola, «Ejecutar»/«Detener», marcas y avisos restaurados y pestañas reordenables. Lo siguiente está en `docs/PROXIMO.md`.
- CI: ante un fallo por tiempo en Actions, reproducir con `TDB_FAKE_LAG` y `taskset -c 0,1` (`scripts/README.md`, «Máquinas lentas y CI»).
