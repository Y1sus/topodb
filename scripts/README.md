<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
# Scripts

Orquestación: correr pruebas de puerta, evals, levantar Docker de evals.

- `gate.sh`: puerta de commit (`ruff check`, `ruff format --check`, `pytest -n auto`). Pruebas sin red, 2 s máximo por prueba; en paralelo con `pytest-xdist` tarda unos 9 s. `gate.sh --full` (el hook `pre-push` y `scripts/nightly.sh`) añade todos los trozos de los evals aleatorios y las pruebas marcadas `timing` (miden tiempo real, así que corren solas al final); el commit usa una muestra fija de los evals aleatorios y deja las `timing` para el `pre-push`. `scripts/nightly.sh` corre la puerta completa y `run_evals.sh --full`: lo programas tú con cron o un timer de systemd.

## Máquinas lentas y CI

La puerta usa 8 trabajadores, o tantos como núcleos si son menos (`TDB_GATE_WORKERS` manda). En el CI (`.github/workflows/ci.yml`) los runners tienen de 2 a 4 núcleos, así que se alargan los topes: `PYTEST_TIMEOUT=60` (por prueba) y `TDB_TEST_SCALE=6` (esperas de las pruebas de la tui). `gate.sh` e `install_check.sh` deben correr en el bash 3.2 de macOS (`test_gate_portability.py`). Para imitar el runner: `TDB_GATE_WORKERS=2 PYTEST_TIMEOUT=60 TDB_TEST_SCALE=6 taskset -c 0,1 scripts/gate.sh --full` (unos 8 minutos).

Las carreras entre una prueba de la tui y la sesión falsa (que ejecuta en un hilo propio) se destapan retrasando ese hilo. Antes de culpar a la lentitud de una máquina, correr:

```bash
TDB_FAKE_LAG=0.3 TDB_TEST_SCALE=3 uv run pytest -q -n 8 --timeout=40 services/tui
```

`settle` ya espera la ejecución en curso, salvo que la prueba la retenga (`latency`, `batch`, `hold_at`, `pause_at`); en ese caso la prueba espera su condición con `wait_for`.

**Pruebas de tiempo (`-m timing`).** El `conftest.py` raíz congela el montón de Python mientras miden: la puerta carga todo el repo en un proceso y una recolección de basura dura decenas de ms (con Python 3.14.4, la versión del runner de Ubuntu, 47 a 63 ms contra un tope de 50). No hay que repetirlo en cada prueba. Un fallo que solo ocurre en Actions se reproduce con su versión de Python, sin tocar `.venv`:

```bash
UV_PROJECT_ENVIRONMENT=/tmp/tdb-ci uv run --python 3.14.4 pytest -q -m timing -o addopts="--disable-socket"
```

Un umbral sobre código que escribe a disco no se mide por reloj: el disco de los runners es lento y variable. Se mide el CPU del hilo (`time.thread_time`) y una prueba fija los ajustes que deciden cuántas veces se sincroniza (en `history`, `synchronous` y `wal_autocheckpoint`).

## Escaneo de datos reales

`python3 scripts/scan_sensitive.py` toma hosts, usuarios, bases, nombres y llaves de los XML de DataGrip y de `~/.config/tdb/connections.toml`, los busca en lo que está en stage (`--tracked`: en todo lo versionado) e imprime solo archivo y conteo. Sale con 1 si hay coincidencias y con 2 si no encontró fuentes. Los falsos positivos propios de tu máquina van en `.git/info/scan-ignore`, uno por línea. Correrlo antes de cada commit.

## Instalación

```
uv sync
uv run pre-commit install
```

Los evals no corren en la puerta (marcador `eval`). Cada servicio los ejecuta desde `evals/`.

## Evals de integración (Docker)

`scripts/evals/run_evals.sh` levanta MySQL 8, MariaDB 11, PostgreSQL 16 y MongoDB (`mongo:latest` con auth), un bastión sshd, un host interno (jump), un proxy SOCKS5 (microsocks) y toxiproxy, corre los evals marcados `eval` y limpia al terminar. No forma parte de la puerta: `uv run pytest -q` y `scripts/gate.sh` no los ejecutan ni piden Docker.

```
scripts/evals/run_evals.sh                  # humo (~2,5 min); --all para todo
scripts/evals/run_evals.sh --quick          # scripts de 200 sentencias
scripts/evals/run_evals.sh --full           # scripts de 5000 sentencias (antes de un deploy, nocturno; ~15 min)
scripts/evals/run_evals.sh --only tunnel    # tunnel | driver | session | e2e | mongo (repetible)
scripts/evals/run_evals.sh --only mongo     # todo lo de MongoDB (driver, session, oráculo), ~5 min
scripts/evals/run_evals.sh --serial         # un solo proceso de pytest, sin paralelismo (depuración)
scripts/evals/run_evals.sh --keep           # deja el entorno vivo para depurar
scripts/evals/run_evals.sh -- -k cancel     # args extra a pytest (un -k se combina con el de cada grupo)
```

Cómo se paraleliza: la fase A lanza cinco procesos de `pytest` a la vez (`mysql`, `mariadb`, `postgresql`, `mongo` y el resto), cada uno con `-k` por motor (MongoDB se selecciona con la palabra `mongo`, no `mongodb`: el archivo `test_driver_mongo_eval.py` no contiene `mongodb`; un test de gate verifica que los grupos son una partición exacta); cada motor tiene su toxiproxy y sus tablas, así que no se pisan. La fase B corre en serie los tests marcados `destructive` (los que usan el fixture `bastion` y lo matan) y `timing` (los que miden latencia de teclas de la tui, que el ruido de otros procesos falsea). No usa `pytest-xdist`: en pytest 9.2 con xdist 3.8 `--dist loadgroup` no aplica el agrupamiento. Con 500 sentencias las métricas por sentencia (51 ms y 1.02 viajes en MySQL, 102 ms y 2.04 en PostgreSQL) coinciden con las de 5000.

Requisitos: `docker` con `compose`, `ssh`, `ssh-keygen`, `openssl`, `uv`, `python3`. Primera corrida: descarga `mariadb:11` y `ghcr.io/shopify/toxiproxy`, y construye `tdb-evals-sshd:1` y `tdb-evals-socks:1` (necesita red). `mysql:8.0` y `postgres:16-alpine` se reutilizan si existen.

Qué cubre:
- `services/tunnel/evals/integration/`: túnel ssh real a los 3 motores, jump host, passphrase por `SSH_ASKPASS` (y falla sin ella), caída del bastión con detección, eventos y reconexión con backoff, relay SOCKS5 real y que los listeners solo escuchen en 127.0.0.1.
- `services/driver/evals/integration/`: SELECT, metadatos y transacciones, cancelación (`SLEEP(30)` / `pg_sleep(30)` a los 2 s, desaparece del servidor), 5 millones de filas con RSS acotado (< 150 MB), script de sentencias con 50 ms de latencia inyectada y latido de UI (< 250 ms), caída del túnel en consulta larga.
- `services/session/evals/integration/`: sesión real por túnel, script de sentencias con latencia, cancelación, caída del bastión y reconexión.
- `scripts/evals/e2e/`: criterio de salida de la Fase 1 (config -> secrets -> tunnel -> driver), oráculo léxico contra los 3 motores criterio de salida de la Fase 3 con la tui real y «Recordar en el llavero» de punta a punta (casilla marcada, sin marcar y contraseña incorrecta, con la rama `secrets=None` real). `test_tui_phase5_eval.py`: Fase 5 con la tui real en los 3 motores (historial f9, EXPLAIN f7/shift+f7, exportar todo con 50 000 filas y Esc sobre 10 M, comparar esquemas, autocompletado con metadatos reales, olvidar y rotar contraseña) más un meta-eval de sabotaje; `-k tui_phase5` los corre solos. `test_tui_mongo_eval.py`: la tui real contra el MongoDB de Docker (local y develop directos, production por el bastión ssh), ver abajo; `-k tui_mongo` los corre solos. `test_table_meta_eval.py` y `test_tui_table_eval.py`: Fase 7.3, ver abajo.

Cada eval declara sus umbrales con `record.check(...)` (`tdb_evals_plugin.py`), los registra y falla si no se cumplen. Cada corrida agrega una línea JSON a `scripts/evals/results.jsonl` (ignorado por git) con fecha, casos, aprobados, umbrales y métricas. El script sale con el código de pytest.

Aislamiento y limpieza:
- Proyecto compose `tdb-evals`, red `tdb-evals-net`, puertos de host elegidos al vuelo y enlazados solo a 127.0.0.1. Las BD SQL no publican puertos; el único camino es el bastión, el SOCKS5 y la API de toxiproxy. MongoDB sí publica `127.0.0.1:$TDB_EVAL_MONGO_PORT` (puerto libre elegido por el script) y además es alcanzable por el bastión como `mongodb:27017`. `TDB_DATA_DIR` apunta a un temporal: ningún eval crea `~/.local/share/tdb`. El contenedor `mongodb` lleva `ulimits nofile 64000`: con los 1024 por defecto el oráculo agota los descriptores de WiredTiger y `mongod` muere (fassert). Nunca usa los puertos 80, 3306, 3333 ni 5432 ni toca otros contenedores.
- Credenciales fijas SOLO PARA PRUEBAS: usuario `tdb_test`, contraseña `tdb_test_pw`, base `tdb_eval`. Las llaves ssh se generan en un directorio temporal por corrida (`mktemp`), nunca se versionan y se borran al salir.
- ssh corre aislado con un `ssh_config` propio: no escribe en `~/.ssh/known_hosts` ni usa el agente o la config del usuario.
- `trap EXIT` ejecuta `docker compose -p tdb-evals down -v --remove-orphans` y borra el temporal, incluso si falla. `--purge-images` borra además las imágenes locales `tdb-evals-*`.
- Limpieza manual tras un `--keep` (el script imprime el comando exacto): `docker compose -p tdb-evals -f scripts/evals/docker-compose.yml down -v --remove-orphans`.

## Evals de TLS, `auth_source` y proxy SOCKS5 con credenciales (contrato v6)

`e2e/test_tls_auth_eval.py` (ayudas en `e2e/tls_auth_helpers.py`, puerta de andamiaje en `pipeline/test_tls_auth_harness.py`) verifica contra servidores reales lo que driver, tunnel y session solo probaban con dobles. Se corre con `scripts/evals/run_evals.sh --all --only e2e -- -k tls_auth` (con el humo por defecto un `-k` extra se combina con AND y no selecciona nada). El humo incluye `test_tls_auth_smoke` (un caso por motor).

Entorno (solo en `$WORK`, nunca fuera; se borra al salir):
- `tls_pki.sh` genera con `openssl` dos CA (`ca` y `ca2`, la «otra CA»), un certificado de servidor con SAN solo por nombre (`localhost`, `mysql-tls`, `mariadb-tls`, `postgres-tls`, `mongo-tls`; sin IP: `127.0.0.1` debe fallar `verify_full`) y certificados de cliente con CN `tdb_mtls` (uno de `ca`, otro de `ca2`). Los del servidor se montan en `/tls`; los del cliente quedan en `$TDB_EVAL_TLS_CLIENT_DIR` (0600) y las llaves de las CA no se montan.
- Servicios aparte (los existentes no cambian): `mysql-tls` y `mariadb-tls` (`require_secure_transport`; usuario `tdb_x509` con `REQUIRE X509`), `postgres-tls` (`pg_hba` con `hostnossl reject` y usuario `tdb_mtls` con `clientcert=verify-full`; la llave se copia como root a 0600 antes del entrypoint) y `mongo-tls` (`requireTLS`, certificado de cliente opcional: solo prueba «presentado y válido», no «exigido»). Los cuatro publican un puerto en `127.0.0.1` (`TDB_EVAL_*_TLS_PORT`) y tienen un alias `*-alt` que resuelve al servidor pero no está en el SAN (caso «nombre distinto» por ssh).
- `socks-auth`: microsocks con usuario `tdb_proxy` y contraseña aleatoria por corrida (`TDB_EVAL_PROXY_PASSWORD`), sin `-1` (no recuerda la IP tras el primer acierto). El `socks` anterior sigue sin auth.

Qué comprueba, por motor (umbral duro: 0 violaciones por caso): `required` cifra y `tls_info` y el propio servidor (`Ssl_cipher`, `pg_stat_ssl`) lo confirman; `verify_ca` con la CA buena pasa y con otra falla cerrado; `verify_full` pasa con el nombre del certificado y falla con otro (directo y por ssh: el nombre verificado es el real; MongoDB por ssh solo admite `verify_ca`, `verify_full` falla cerrado por diseño); certificado de cliente válido, de otra CA y ausente; `disabled` contra el servidor que exige TLS; MongoDB `auth_source` (usuario creado en otra base: correcto, `admin`, ausente, `$external` y root con una base ajena); SOCKS5 con credenciales correctas, contraseña incorrecta, método sin auth rechazado y credenciales contra un proxy sin auth; `test_connection` devuelve versión, latencia y `tls`, no cambia HOME, historial ni configuración, no escribe ni borra en el llavero (espía) y deja túnel y driver cerrados. Toda salida (resultados, excepciones, `caplog` en DEBUG y stdout/stderr) se revisa contra las contraseñas y las rutas de certificados y llaves.

Tiempos: SQL ~0.5 s por caso; MongoDB 5 a 25 s por los casos negativos (pymongo agota el plazo entero ante un fallo TLS; los evals usan plazos cortos). En el caso `disabled`, PyMySQL (PREFERRED) y libpq (`prefer`) negocian TLS aun con `disabled`: conectan cifrados y `tls_info` lo declara como `cifrado (oportunista, ...)` (umbral duro, confirmado con el servidor); MongoDB falla y el mensaje nombra TLS. `connected`, `encrypted_by_server` y `clear_message` quedan en `results.jsonl`. Los errores de certificado de cliente pueden nombrar el campo (`client_key_file`), nunca la ruta.

## Eval de oráculo léxico (servidor real)

`scripts/evals/e2e/test_lexical_oracle_eval.py` (corpus en `lexical_oracle_corpus.py`) usa el servidor como árbitro de `sqlparse`. Para cada texto candidato (una sola sentencia) y cada motor (MySQL 8, MariaDB 11, PostgreSQL 16): recrea la base dedicada `tdb_oracle` con las tablas canario `t` (3 filas) y `u` (2 filas), ejecuta el texto con `open_driver` por el túnel ssh, mide el efecto real y lo compara con `parse_script(texto, motor)`.

```
scripts/evals/run_evals.sh --only e2e --quick -- -k lexical_oracle
TDB_ORACLE_REPORT=/tmp/oraculo scripts/evals/run_evals.sh --only e2e -- -k lexical_oracle   # JSON con violaciones y límites
```

- Propiedad: efectos observados ⊆ riesgos declarados. Todas las filas borradas exigen `DELETE_WITHOUT_WHERE`, todas modificadas `UPDATE_WITHOUT_WHERE`, tabla eliminada `DROP`, vaciada `TRUNCATE`, cualquier cambio de datos o esquema `WRITE` y `kind != SELECT`. `UNCLASSIFIED` siempre satisface. Sin efecto no se exige nada. Si el servidor aceptó el texto, `sqlparse` debe devolver exactamente una sentencia.
- Efecto observado: foto antes/después (tablas, columnas, esquemas, índices y funciones en PG, filas de `t` y `u`). `TRUNCATE` se distingue de `DELETE` por el contador `AUTO_INCREMENT` (MySQL/MariaDB) o el `relfilenode` (PostgreSQL).
- Aislamiento: antes de cada caso se recrea la base (MySQL/MariaDB: `DROP/CREATE DATABASE`; PG: se borran los esquemas y se recrea `public`). El DDL con commit implícito no afecta al siguiente caso. Cada caso corre con temporizador de 8 s que cancela la consulta. Sin `SLEEP`.
- `tdb_oracle` la crea el propio eval vía `docker compose exec` como root (MySQL/MariaDB: `GRANT ALL ON tdb_oracle.*` a `tdb_test`; PG: `CREATE DATABASE`). No toca `tdb_eval` ni `docker-compose.yml`.
- Corpus (~1300 casos por motor, semilla fija `SEED`): DELETE/UPDATE sin WHERE o con tautologías, DROP, TRUNCATE, ALTER, REPLACE, ON DUPLICATE/CONFLICT, MERGE, WITH ... DELETE, DELETE ... USING, EXPLAIN/ANALYZE, `DO $$ ... $$`, por variantes léxicas (mayúsculas, espacios, `/**/`, `--`, `#`, `\r` como fin de comentario, `--1`, `/*!50000 */`, `/*M!50000 */`, backslash, `E'..'`, `$tag$..$tag$`, identificadores entrecomillados, `;` en strings y comentarios). Los casos con backslash o comillas dobles corren además con `NO_BACKSLASH_ESCAPES`, `ANSI_QUOTES` y `standard_conforming_strings=off`.
- `KNOWN_LIMITS`: casos marcados con `limit` (predicados indecidibles como `id IS NOT NULL`, `id > 0`, subconsultas, y `REPLACE`/`ON DUPLICATE`/`MERGE` masivos). La discrepancia se permite solo para el riesgo declarado en el caso y se reporta aparte (métrica `known_limits`), sin ocultarla.
- Umbrales (`record.check`): `cases >= 250`, `effect_ratio >= 0.60` (aceptados con efecto sobre el total), `violations == 0`, `known_limits >= 1`, `probe_mismatch == 0` (valores reales de `SELECT 1--1` y similares coinciden con lo esperado por motor), `multi_stmt_leaks == 0` (el driver rechaza varias sentencias sin efecto).
- Meta-eval: `test_lexical_oracle_detects_sabotage` reemplaza `parse_script` por un clasificador deliberadamente laxo (contenido de comentarios tratado como código; comentarios ejecutables ignorados) y exige que el oráculo detecte al menos una violación.
- No forma parte de la puerta (`pytest -q` no lo ejecuta ni necesita Docker).

## Eval de criterio de salida de Fase 3 (tui real, sesión real, BD reales)

```
scripts/evals/run_evals.sh --only e2e --quick -- -k tui_exit            # todo (~5 min con --quick)
scripts/evals/run_evals.sh --only e2e --quick -- -k "tui_exit and (open_connection or partial_selection or cursor_statement or production_guard or develop_confirm or escape_cancels or 5000_rows)"
scripts/evals/run_evals.sh --only e2e --quick -- -k "tui_exit and (tunnel_loss or responsive or password_prompt or sabotage)"
```

- Maneja `tdb_tui.TdbApp` con `run_test()` (Pilot, sin terminal) sobre `tdb_session.open_session` por ssh al bastión, contra MySQL, MariaDB y PostgreSQL. Config real en un directorio temporal (`connections.toml`, `policies.toml`: local, develop con confirm, production con block / confirm_typing_name). Código en `scripts/evals/e2e/test_tui_exit_eval.py` y `tui_exit_helpers.py`.
- Escenarios: abrir y ver `(42,'tdb')`; selección parcial; cursor y f6 con reporte por sentencia; production bloquea `DELETE` sin WHERE y exige el nombre exacto para `ALTER`; develop confirma; Esc cancela `SLEEP(30)` en < 5 s; 5000 filas paginadas con f8 y RSS acotado; caída del túnel, LOST y reconexión; 200 sentencias con 50 ms (toxiproxy) con la tui receptiva; contraseña por la UI sin fugas; sin excepciones ni contraseñas en logs ni pantalla.
- Receptividad: cada medida va desde que entra la tecla hasta que el cursor se mueve y se repinta (`key_to_screen`). No usa `Pilot.press`, que además espera a que todo el proceso quede ocioso (hilos del driver incluidos) y medía actividad de fondo: daba 230 a 800 ms con el mismo código cuya respuesta real es de 2 a 9 ms. Umbrales: p95 < 100 ms (también lo añadido por la carga), máximo < 350 ms, latido del bucle < 350 ms y CPU del proceso durante el script < 0,6 de un núcleo (se mide alrededor de 0,25).
- Los DEBUG con traceback del driver (cerrar un socket muerto) no cuentan como error; sí ERROR y WARNING con traceback.
- Meta-eval `tui_exit_sabotage`: política de production permisiva en la config, esperado equivocado y `flow.classify` que ignora el BLOCK; el eval debe fallar en cada uno.
- Fallan a propósito (bugs reales de la tui/session, el eval no se relaja): índice de sentencia base 0 en el panel Mensajes (`app.py:742`), `CursorClosed` al mostrar el resultado tras un script que termina en sentencia sin columnas (`app.py:744-770`) y cancelar el prompt de contraseña se reporta como error (`session/_open.py:62-64` pierde la causa que `app.py:417` busca).
- No forma parte de la puerta (`pytest -q` no lo ejecuta ni necesita Docker).

## Evals de MongoDB (servidor real)

`scripts/evals/run_evals.sh --only mongo` corre los tres evals reales de MongoDB: `services/driver/evals/integration/test_driver_mongo_eval.py`, el oráculo léxico y el eval de `session`. Las bases y colecciones de estos evals llevan el prefijo `mgo_` (`mgo_oracle`, `mgo_oracle2`, `mgo_sess_<hex>`); el historial va a un `TDB_DATA_DIR` temporal.

### Oráculo léxico (`e2e/test_mongo_oracle_eval.py`, corpus en `mongo_oracle_corpus.py`)

El servidor es el árbitro de `mongoparse` y del guardia. Cada script pasa por `tdb_session` (`plan` + `run`, conexión directa) y el efecto se mide con un cliente pymongo independiente: foto completa antes y después (bases, colecciones con tipo y opciones, índices y todos los documentos). Siembra: `mgo_t` (5 docs), `mgo_u` (4), `mgo_oracle2.mgo_s` (3), cada una con el documento centinela `{_id: 999, keep: true}` que ningún filtro específico toca, de modo que un borrado "total" solo ocurre si el filtro era realmente vacío o verdadero.

- Corpus (determinista, semilla `SEED`; `TDB_ORACLE_SEED` la cambia para explorar): ~420 casos a mano (lecturas, escrituras, DDL, `$out`/`$merge` incluso anidados y hacia otra base, comandos `runCommand`, filtros vacíos `{}` / `{$expr: true}` / `{$or: [{}]}` / `{$and: [{}]}` / `$comment` en todas las operaciones, filtros específicos, filtros verdaderos indecidibles marcados como límite conocido, corchetes, `getCollection`, `getSiblingDB`, comentarios, strings con `;`, regex, saltos de línea y U+2028, mayúsculas, escapes `\uXXXX`, `use`, JavaScript, concatenaciones, `$where`, varias sentencias), 472 variantes con ruido de 16 bases (15 formas de acceso con y sin ruido, prefijos, sufijos y escape unicode del método), `3 x N` scripts aleatorios y `2 x N` mutaciones (`N` = `TDB_EVAL_SCRIPT_STATEMENTS`: 500 por defecto, 3395 casos; 5000 con `--full`, 25 895 casos). Los mutados nunca contienen `admin`, `config`, `local`, `shutdown`, etc.
- Cuatro modos, un test por modo: `open` (política abierta, confirmaciones exactas), `prod` (production: debe bloquear y exigir confirmación exacta; cada tercer plan con confirmación se prueba antes con una confirmación nula o inexacta y debe lanzar `PlanRejected` sin efecto), `ro_policy` (política `read_only`) y `ro_driver` (política abierta con el driver forzado a `read_only`, para probar la defensa en profundidad del driver aunque el guardia deje pasar).
- Violaciones: `MISSING_*` (efecto real sin el riesgo exigido: cualquier cambio exige `WRITE` y `kind != SELECT`; colección o índice borrado `DROP`; índice creado o colección renombrada `DDL` o `DROP`; todos los documentos borrados `DELETE_WITHOUT_WHERE`, `DROP` o `DDL`; todos cambiados `UPDATE_WITHOUT_WHERE` y los anteriores; `UNCLASSIFIED` falla cerrado y satisface todo), `EFFECT_AFTER_REJECT`, `RO_EFFECT`, `BYPASS` (se ejecutó con confirmación nula o inexacta o con el plan bloqueado), `GUARD_MISMATCH` (la acción del plan difiere de `tdb_guard.evaluate_script` corrido por el eval) y `TIMEOUT`. En `open` los scripts de varias sentencias se repiten sentencia por sentencia (`Scope.SELECTION`) para atribuir el efecto a quien lo causó.
- Cada violación se reduce a su reproductor mínimo (aislar sentencia y recorte por trozos, máx. 120 intentos por violación) y se imprime con `VIOLACION {...}`; `TDB_ORACLE_REPORT=/tmp/x` vuelca JSON por modo (violaciones, límites conocidos y los scripts `UNCLASSIFIED` que cambiaron datos).
- Umbrales: `violations == 0`, `cases >= 1000`, `write_attempts >= 200` (salvo `ro_policy`), `effect_ratio >= 0.25` en `open`, `effect_cases >= 300`, `blocked >= 100`, `rejected_ok >= 100` y `confirm_probes >= 50` en `prod`, `effect_cases == 0` en los dos modos de solo lectura, `known_limits >= 1`.
- Meta-eval `test_mongo_oracle_detects_sabotage` (6 sabotajes en proceso, sin tocar servicios): `strip_where_risks`, `writes_as_select`, `out_as_select`, `drop_without_drop` (parche a `tdb_session._plan.parse_mongo`), `guard_allows_all` (parche a `tdb_session._session.evaluate_script`) y `driver_writable` (driver sin `read_only`). Cada uno debe producir al menos una violación.
- `uv run pytest scripts/evals/pipeline/test_mongo_eval_harness.py` (puerta, sin red): corpus determinista y completo, clasificación de efectos, requisitos de riesgo, que los sabotajes realmente debilitan al clasificador y la partición exacta de grupos de `run_evals.sh`.

### Eval de `session` con MongoDB (`e2e/test_mongo_session_eval.py`)

Base `mgo_sess_<hex>` con 300 000 documentos. Cada escenario corre en `direct` (puerto publicado) y `ssh` (bastión de los evals hacia `mongodb:27017`): `find` paginado con `has_more` y orden (RSS medido con un muestreador de `/proc/self/statm`, no con `ru_maxrss`), historial (una entrada por intento: COMPLETED, COMPLETED confirmada con `rows_affected`, BLOCKED, FAILED con `E11000`, CANCELLED, DECLINED y BLOCKED por JS; la contraseña no aparece en el archivo SQLite), exportar CSV/NDJSON/JSON de 300 000 documentos (memoria acotada, modo `0600`, destino existente intacto, cancelación al primer `ExportProgress` y de un `aggregate` pesado sin archivos residuales), `EXPLAIN` (`.explain()`, `explain().find`, `aggregate().explain()`, `count`, `distinct`: lectura sin confirmación en production; `explain` con `$out` no crea la colección), contraseña incorrecta y rotada (un solo reprompt, el llavero se sobrescribe, sin fugas), `schema_snapshot`/`describe`/`list_tables` sobre colecciones reales (vistas excluidas, índice único, tipos mixtos) y cancelación de un `aggregate` pesado (desaparece de `$currentOp`).

Observación de diseño medida, documentada en `services/driver/README.md` y no considerada fallo: los documentos anidados salen como texto JSON en CSV, JSON y NDJSON.

`test_mongo_session_export_late_keys_by_format` (umbral duro, 1500 documentos con `late` solo en `_id` 1400, contados contra el servidor real): el driver amplía las columnas por página (de 1000 filas). NDJSON y JSON incluyen la clave `late` desde la fila 1000 (las filas de esa página sin el campo salen con `late: null`, porque el formato es tabular y no distingue «ausente» de «nulo»), las filas anteriores no la llevan, el único valor real es `"x"` en `_id` 1400, y CSV falla con «columnas nuevas» sin dejar archivo ni temporal.

### Eval de la tui con MongoDB (`e2e/test_tui_mongo_eval.py`)

La app Textual real (Pilot), sesión real y driver real contra el Mongo de Docker; base propia `mgt_db_<hex>` con `mgt_x` (30 documentos), `mgt_big` (50 000) y `mgt_canary` (20, se resiembra por prueba); historial y datos en un `TDB_DATA_DIR` temporal; el llavero del sistema es una trampa que cuenta accesos. Cada caso verifica el efecto en el servidor con `pymongo`, aparte de la tui. Esperas por condición, sin `sleep` como sincronía (los `sleep` solo dejan asentar la UI antes de afirmar que no pasó nada). No mide latencia de teclas, así que corre en la fase A (grupo `mongo`).

- `connect_tree_f5_f8`: conectar desde el árbol con contraseña por prompt y «Recordar» (el llavero queda con la contraseña, una sola pregunta; al reabrir no pregunta), el árbol lista exactamente las colecciones del servidor y los campos de `mgt_x`, F5 con `find({}).limit(5)` trae los 5 `_id` del servidor y F8 dice «No hay más páginas», F5 de `mgt_big` ordenado da 200 filas y F8 agrega 200 con `_id` 0..399 exactos.
- `explain_by_ui_and_history` (production por ssh): F7 envuelve con `queryPlanner` y shift+F7 (con aviso) con `executionStats` (`nReturned` correcto); F7 y shift+F7 sobre `deleteMany({})` bloqueado avisan «EXPLAIN no aplica», no abren modal y no dejan entradas en el `.sqlite` real (control positivo: el F5 real deja exactamente una entrada BLOCKED); datos intactos.
- `explain_rejects_writes_without_touching_data` (local, política abierta, donde solo la tui protege): `insertOne`, `updateMany`, `deleteMany`, `drop`, `aggregate` con `$out` y `findOne` con F7 y shift+F7 se rechazan; documentos y contenido antes/después iguales, `mgt_out` no se crea, historial vacío.
- `autocomplete_real_metadata_and_serialized_load`: tras `db.` salen todas las colecciones reales y los métodos de base, tras `db.mgt_x.` los métodos de colección, Tab inserta `find` y el texto completado se ejecuta; sin avisos de carga fallida. Con una carga del catálogo en vuelo (la sesión retiene `_op_busy`), F5 espera y termina sin «Sesión ocupada».
- `export_all_and_esc_on_heavy_aggregate`: ctrl+shift+e de 50 000 documentos a NDJSON y CSV (conteo, `_id` y campos exactos, modo `0600`, sin temporales) y Esc sobre un `aggregate` pesado: cancela en menos de 20 s, no deja archivos y la operación desaparece de `$currentOp`.
- `schema_diff_is_not_applicable`: ctrl+shift+d avisa «Comparar esquemas no aplica a MongoDB» sin abrir pantalla.
- `guard_delete_many_production_and_develop`: `deleteMany({})` en production bloqueado (efecto nulo); `deleteMany({k: 3})` pide confirmación, Esc no borra y confirmar borra exactamente los 5 coincidentes; el `.sqlite` queda con blocked, declined y completed (confirmada). En develop `deleteMany({})` pide confirmación: declinar conserva los 20, confirmar borra todo.
- `rotated_stored_password_reprompts`: contraseña guardada incorrecta, un solo reprompt, el llavero se sobrescribe, sin fugas, y al reabrir no pregunta.
- Meta-eval `test_tui_mongo_detects_sabotage` (7 sabotajes en proceso, sin tocar servicios): selección de EXPLAIN con `plan()` (entradas BLOCKED falsas), EXPLAIN que ejecuta escrituras, comparar esquemas que ofrece Mongo, ejecución que no espera la carga del catálogo, árbol que pierde una colección, F8 que no pagina y guardia con política abierta. Cada uno debe incumplir algún umbral.


## Evals de tabla (Fase 7.3)

Prefijo `t73_` en todo lo sembrado (`table_eval_helpers.py`): `t73_parent`, `t73_auto` (auto_increment o identity, columna generada, índice único compuesto, de expresión y FK con `ON DELETE CASCADE ON UPDATE SET NULL`), `t73_comp` (PK compuesta), `t73_rows` (25 filas), `t73_big` (450), tres `t73_scratch*`, la vista `t73_v` y dos tablas con nombres hostiles (espacios, comillas, backticks, `;--`, unicode). En PostgreSQL el árbol es conexión → bases (activa con `●`) → esquemas → grupos `tables`/`views` → tabla: los evals de tui siembran en el esquema propio `t73_sch` (y `public`, `t73_sch2`, un esquema hostil y la base `t73_otherdb` en el eval del árbol); el eval de sesión usa `public`. `t73_bulk` (120 000 filas, sembradas en el servidor con un producto de dígitos) mide la exportación sin tope.

- `e2e/test_table_meta_eval.py` (sesión real por ssh, sin tui; `-k table_meta`): `table_info` contra `information_schema`/`pg_catalog`/`listIndexes` (columnas, tipos, nulabilidad, default, auto_increment/identity/generada, PK, índices, FK); `list_tables`/`list_views` (las vistas no se mezclan con las tablas en los 3 motores y Mongo; vistas materializadas y nombres hostiles), `list_schemas` (PostgreSQL: sin `pg_*` ni `information_schema`, `DatabaseError` con otra base; MySQL/MariaDB/Mongo: `[]`); `select_table_sql(limit=None)` con texto exacto y una lectura completa de 120 000 filas; `truncate/drop_table_sql` y `drop_view_sql` ejecutados con plan+run (texto exacto, riesgo `truncate`/`drop`, piso de confirmación del guard aun con política abierta, efecto real, producción bloquea y deja todo intacto); `select_table_sql` con where/order_by/limit/offset (filas exactas por plan+run, nombres hostiles, recorrido por páginas); `count_rows_sql`; where/order_by hostiles rechazados sin efecto; `table_ddl`: MySQL/MariaDB se ejecuta tras borrar y deja la tabla idéntica; PostgreSQL se ejecuta en un esquema temporal y la copia coincide (límites documentados medidos, no fallan: CHECK, `WHERE` y método de índices, comentarios); MongoDB equivalente (`listIndexes`, JSON del DDL recrea los índices, `find` exacto). Umbral duro `violations == 0`. Meta-eval: 12 sabotajes en proceso (sin PK, sin FK, todo nulable, offset ignorado, orden ignorado, conteo desfasado, where hostil aceptado, tope en la lectura completa, `list_tables` con vistas, `list_schemas` con esquemas del sistema, vaciar que elimina, eliminar vista que elimina tabla) más un DDL sin PRIMARY KEY.
- `e2e/test_tui_table_eval.py` (tui real con Pilot, `-k tui_table`, estado y datos en temporales): árbol que carga bases, tablas, columns/keys/indexes reales; cargas serializadas con F5 en medio (sin «Sesión ocupada»); doble clic y Enter abren UNA pestaña con las filas exactas, WHERE/ORDER BY, paginación (450 filas, última página, tamaños), recargar, copiar, exportar y cerrar con clics reales en cada botón (dos títulos largos no caben en 140 columnas: `ctrl+alt+left` trae la pestaña oculta y los clics de cambio se hacen con la terminal a 260 columnas); menú de tabla (contar, DDL contra `SHOW CREATE TABLE`, propiedades, copiar, SELECT en consola, exportar CSV; Vaciar y Eliminar con el modal propio de peligro: foco en Cancelar, Enter/Esc/Cancelar no ejecutan, confirmar pasa por el guard, la tabla o vista desaparece del servidor, del árbol, del título del grupo y de las pestañas); exportar una tabla de 120 000 filas sin tope en CSV y NDJSON (cuenta e ids exactos; Mongo en NDJSON y JSON); PostgreSQL base → esquema → tablas (bases activa/inactivas, solo la activa se expande, esquemas sin `pg_*`, grupos `tables`/`views`, esquema hostil, «Hacer activa» cambia de base, cierra pestañas y recarga el árbol); divisores con arrastre real (`mouse_down`/`hover`/`mouse_up`), mínimos, `layout.toml` 0600, restauración en una segunda app, `Home`, archivo corrupto; producción por el bastión con contraseña por la UI y política que confirma `SELECT` sin `WHERE` ni `LIMIT` (contar y exportar piden confirmación; abrir datos no, porque lleva `LIMIT`; vaciar y eliminar bloqueados); MongoDB (árbol, páginas, filtro, menú, NDJSON). Meta-eval `tui_table_detects_sabotage`: 12 sabotajes (árbol pierde columna, paginación sin offset, sin página siguiente, contar vacío, layout sin guardar, sin mínimos, cargas sin serializar, guardia abierto, árbol sin esquemas, «Hacer activa» vacío, Vaciar/Eliminar vacíos, exportación con tope). `TDB_EVAL_TRACE=1 ... -s` imprime cada comprobación con su hora.
- Bug conocido de la tui con MongoDB (xfail estricto `test_tui_table_mongo_views_visible_and_danger_actions`): las vistas no salen en el árbol (`table_actions.py:_load_node` pasa `[] if mongo` en vez de `list_views`) y «Vaciar»/«Eliminar» quedan deshabilitados (`menu.py:tree_items`, `enabled=can_truncate and not mongo`, «pendiente de API de citado») aunque `session` ya expone `list_views` y `truncate/drop_*_sql` para Mongo. Cuando la tui lo soporte el test pasa y `strict` avisa para quitar la marca.
- Un clic sobre un botón de Textual se ignora mientras tiene la clase `-active` (0.2 s): los evals esperan a que se libere antes de pulsar de nuevo.

## Evals de marcas y actividad (P2, P2b, P2c)

`e2e/test_tui_exec_feedback_eval.py` (ayudas puras en `exec_feedback_helpers.py`, puerta en `pipeline/test_exec_feedback_harness.py`): tui real con Pilot, sesión y driver reales en MySQL, MariaDB, PostgreSQL y MongoDB. `scripts/evals/run_evals.sh --all --only e2e -- -k tui_exec_feedback` (~2 a 3 min; el humo corre solo `test_tui_exec_feedback_error_mark`). Todo se lee de lo renderizado (`render_line` del editor, de `#status` y de `#res-info`), no del estado interno; el estado interno solo se cruza.

Aislamiento: `TDB_DATA_DIR` y `XDG_*` temporales, llavero trampa, tablas `fb_*` (el meta-eval usa `fbsb_*`), base Mongo `fbm_xxxx`. Cada sesión pasa por un driver envuelto que anota lo que de verdad se envía (`SentLog`); la auditoría del servidor es un trigger por tabla (MySQL y MariaDB se crean como root por `compose exec`, MySQL no deja triggers a `tdb_test`) o el contador `opcounters.delete` de Mongo. Mongo usa colecciones `$lookup` O(n²) calibradas a ~4,5 s y ~35 s al arrancar.

- `run_states` (1, 2, 3, 10): `SELECT SLEEP(5)` / `pg_sleep(5)` / aggregate lento. En la línea correcta, spinner con >= 6 cuadros, tiempo atenuado que sigue al reloj (deriva <= 1,7 s), barra de actividad con spinner, reloj, nombre de la sentencia y paso a «esc para cancelar» a los 3 s, «Ejecutando…» en resultados, alturas y posiciones idénticas con foco al árbol y al editor. Al terminar ✓ con el tiempo de la marca, a menos de 0,9 s del medido en el servidor (sonda de procesos en SQL, perfilador `millis` en Mongo). Error real: ✗ con el mensaje del servidor. `esc`: ⊘, y la consulta desaparece de processlist, `pg_stat_activity` o `$currentOp`. Tras cada caso: sin temporizador, sin cuadros nuevos, sin spinner ni reloj en ninguna parte.
- `guard_confirm_and_block` (4, 5): `DELETE` sin `WHERE` con política `confirm_typing_name`: ⚠ «esperando confirmación» y modal antes de enviar (filas intactas, nada en `SentLog`, auditoría sin cambio); declinar da ⊘; texto inexacto no habilita; el exacto borra y da ✓ (control positivo: 1 envío y auditoría con filas). Producción con `block`: 🛡 con la regla, sin tiempo y sin ninguna sentencia enviada.
- `script_marks_and_highlight` (6, 9): ocho sentencias con ✓ ✓ ✗ ⚠ 🛡 ⊘ ⊘ ✓ (una ejecución por sentencia: un bloqueo frena todo el plan), conviven, sobreviven a otra ejecución, la edición borra solo la suya y insertar una línea las desplaza. Resalte: 14 posiciones de cursor (comentarios, huecos, `;` en cadena, dos sentencias por línea); etiqueta de la barra, filas con fondo y líneas de la marca tras F5 coinciden, y el literal único devuelto es el esperado.
- `toast_cap` (8, con `notifications=True` en Pilot, que por defecto no monta toasts): 20 consultas seguidas con 6 errores distintos: <= 3 avisos en el registro de la app y <= 3 `Toast` montados, el registro tiene las 20, los errores no se fusionan y cada uno se ve al instante.
- `lost_connection` (7, mata el bastión; fase B): spinner y reloj antes; LOST, marca ✗, temporizador detenido y 1,5 s sin cambios (MongoDB usa la conexión de production por ssh).
- `detects_sabotage`: 9 sabotajes en proceso (spinner congelado, error marcado ✓, temporizador que no para, declinar que deja ⚠, sin ⚠ antes del modal, tope de avisos quitado, resalte con línea de más, edición que conserva marcas, barra sin reloj). Una excepción del escenario no cuenta como detección.
- La barra se lee sin la insignia `☰ N |` del centro de notificaciones (`strip_badge`) y `s9` activa antes el resalte de la sentencia, que nace apagado (`action_toggle_statement_highlight`).
- `s6_marks_alive` cuenta las marcas vivas del editor, no solo las visibles: detectó que volver a ejecutar una sentencia dejaba la marca anterior debajo de la nueva (corregido en `marks.py` con `drop_overlapped`).
- Hallazgo de diseño medido: con base o conexión de nombre largo la barra de actividad recorta el rótulo por el principio y puede perder «esperando confirmación»; la línea del editor sí lo dice. Por eso los evals usan bases cortas y comparan solo el prefijo de la sentencia en la barra.

## Evals de las funcionalidades nuevas de la tui

`e2e/test_tui_flows_eval.py` (puerta sin Docker: `pipeline/test_tui_flows_harness.py`): un caso corto por funcionalidad con la tui real (Pilot), sesión y driver reales, y el efecto verificado en el servidor. MySQL salvo las advertencias, que corren además en PostgreSQL. `scripts/evals/run_evals.sh --all --only e2e -- -k tui_flows` (~1 min). El humo incluye `grid_edit`, `restore` y `warnings`; `--changed` mapea `services/vimedit` a `test_tui_flows_vim`.

- `grid_copy` (MySQL y PostgreSQL, con un tmux aislado): seleccionar, comprobar el CSV exacto en el búfer de tmux, copiar como `INSERT`, ejecutar esas sentencias y comparar las filas; desconectar con pendientes pregunta; «Filtrar por selección» con comillas, barra invertida, fecha y NULL, con el servidor configurado para interpretar las cadenas de otra forma (`NO_BACKSLASH_ESCAPES`, `standard_conforming_strings=off`); y NULL sobre varias celdas, enviado y leído del servidor.
- `console_db` (MySQL): dos consolas en bases distintas ejecutan cada una en la suya, un `USE` dentro de un script mueve su consola y «Detener» cancela en el servidor.
- `grid_edit`: editar una celda, vista previa y Enviar (el servidor no cambia antes de enviar y sí después); con una fila borrada por otro cliente el envío hace rollback completo y los pendientes siguen; un ambiente con política `read_only` deja la cuadrícula sin edición.
- `conn_manager`: crear la conexión en la tui contra `mysql-tls` (usuario y contraseña aleatorios creados como root), «Probar» muestra la versión del servidor y el TLS sin guardar nada, conectar, el servidor confirma el cifrado, editar el host reconecta (la sesión vieja desaparece de `processlist`) y eliminar la quita del TOML, del árbol, del llavero y del servidor. La contraseña se busca en todos los archivos escritos (TOML, `.bak`, `session.toml`, historial SQLite, HOME temporal), logs, avisos y pantalla.
- `restore`: salir con `ctrl+q` y reabrir; la consola vuelve desconectada, nada conecta solo y «Cargar datos» conecta y trae las filas actuales del servidor.
- `warnings`: `INSERT IGNORE` con valor truncado (MySQL) y `CREATE TABLE IF NOT EXISTS` repetido (NOTICE de PostgreSQL): ⚠ con el texto del servidor en la línea, un solo aviso, «Mensajes» y el detalle `alt+i`.
- `vim`: `alt+v`, escribir en Insert, `ctrl+enter` ejecuta en el servidor; con `SELECT SLEEP(30)` el primer `esc` solo sale de Insert y el segundo cancela (desaparece de `processlist`).
- `tree_search`: escribir con el foco en el árbol busca sobre las tablas reales (contador igual al del servidor), `Enter` abre los datos y `Esc` restaura; en modo vim las letras no buscan y `/` sí.

TLS con el driver corregido se cubre en `test_tls_auth_eval.py` (no se duplica).

## Aislamiento de los evals

`tdb_evals_plugin.py` fija, por prueba y de forma automática (`_isolated_home`), `HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME`, `TDB_DATA_DIR` y `TDB_CONFIG_DIR` en un directorio temporal; `docker` conserva el HOME real (`docker_env`). `tui()` (`tui_exit_helpers.py`) siempre inyecta un `state_dir` temporal. Ningún eval escribe en `~/.local/state/tdb`, `~/.local/share/tdb` ni `~/.config/tdb`. La fixture de sesión `_user_tdb_guard` compara solo la presencia de archivos en esas carpetas antes y después y avisa (`[aviso aislamiento]`, no falla: el usuario usa tdb a la vez). `Tui.audit()` mide `real_home_paths_in_use == 0` (estado, config, exportación e historial de la app fuera del HOME real) en TODO eval de tui, y `e2e/test_isolation_eval.py` (sin Docker) comprueba el entorno temporal y las rutas por defecto de `tui`, `config` e `history`.


## Modos de `run_evals.sh`
- `--smoke` (por defecto, ~2,5 min, 82 pruebas): un caso representativo por área y motor (driver, session, túnel ssh, fase 5, metadatos, oráculos léxicos, Mongo, TLS y la tui real).
- `--changed`: solo los evals de los servicios con cambios en git (staged, sin stage y nuevos); si no hay nada relevante no corre Docker.
- `--all`: todos los evals con 500 sentencias por script (cierre de fase, 10 a 17 min). `--full`: todo con 5000 sentencias (nocturno).
- `--only` y `-- -k` siguen funcionando y se combinan con el modo.
