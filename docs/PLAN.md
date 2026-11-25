<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
# tdb: plan completo

Gestor de bases de datos en terminal para uso personal. Reemplaza DataGrip para ver bases de datos y ejecutar queries.

## Decisiones tomadas

| Tema | Decisión |
|---|---|
| Lenguaje | Python 3.12+ (el equipo tiene 3.14) |
| UI | Textual |
| Motores | MySQL 8, MariaDB, PostgreSQL. MongoDB como prioridad baja (Fase 5) |
| Túneles | `ssh` del sistema (`-L`, `-J`, `-D`), respeta `~/.ssh/config` y el agente |
| Secretos | keyring del sistema, nunca en texto plano |
| Config | TOML en `~/.config/tdb/` |
| Nombre | `tdb` |
| Ruta | `/home/jesus/Documents/Develop/repos/topodb` |

## Punto de partida (DataGrip)

- 30 conexiones: 25 MySQL 8, 4 PostgreSQL, 1 MariaDB.
- Grupos: Local (17), Develop (7), Production (6).
- 13 conexiones con SSH. Varias apuntan a `localhost` con puertos distintos.
- Keymap actual: `ctrl+enter` ejecuta.
- Fuentes: `~/DataGripProjects/datagrip-lion/.idea/dataSources.xml` y `dataSources.local.xml`.
- Problema que resuelve: DBeaver falla al ejecutar bloques grandes en BD remotas.

## Requisitos

1. Conexión a BD remotas por túnel SSH o proxy.
2. Editor de queries con ejecución de selección por atajo (`ctrl+enter` Linux, `cmd+enter` Mac), atajos personalizables.
3. Terminal, editor estilo nano, uso intensivo del mouse (seleccionar, copiar con clic derecho, moverse entre BD).
4. Explorador lateral estilo DataGrip, local y remoto.
5. Carpetas configurables (local, develop, producción y las que quiera).
6. Protecciones por ambiente: confirmación o bloqueo para consultas sin `WHERE`, `DELETE` sin `WHERE`, `DROP`, etc.
7. Interfaz amigable y potente, igual a DataGrip o DBeaver en lo básico, con mejoras.

## Arquitectura

Servicios independientes con contratos. Dos sesiones de Claude nunca deben chocar.

```
tdb/
├── contracts/          # esquemas versionados (Connection, Policy, QueryResult, StatementReport)
├── services/
│   ├── config/         # TOML: conexiones, carpetas, atajos, políticas
│   ├── secrets/        # keyring
│   ├── tunnel/         # ssh -L / -J / SOCKS5
│   ├── driver/         # interfaz común por motor
│   ├── sqlparse/       # split de sentencias + clasificación de riesgo
│   ├── guard/          # políticas por ambiente
│   ├── session/        # orquesta secrets, tunnel, driver, sqlparse y guard (sin UI)
│   ├── history/        # SQLite: historial y auditoría
│   ├── importer/       # DataGrip -> tdb
│   └── tui/            # Textual
├── scripts/            # orquestación
└── docs/
```

Cada servicio tiene `src/`, `tests/` (puerta), `evals/` y `README.md`. Se comunican solo por `contracts/`.

Dependencias entre servicios (flechas = "usa el contrato de"):

```
tui -> session -> guard -> sqlparse
session -> driver, tunnel, secrets
tui -> config
tui -> config, history
importer -> config, secrets
```

## Contratos (v1)

- `Connection`: id, nombre, carpeta, motor, host, puerto, usuario, ref_secreto, tunel (ninguno, ssh, proxy), ambiente.
- `Environment`: nombre, color, política.
- `Policy`: reglas -> acción (`allow`, `confirm`, `confirm_typing_name`, `block`), `read_only`.
- `Statement`: texto, tipo (`select`, `insert`, `update`, `delete`, `ddl`, `other`). Fase 1 solo texto y tipo; tablas y banderas de riesgo llegan en Fase 2.
- `StatementReport`: sentencia, filas afectadas, tiempo, error.
- `QueryResult`: columnas, filas paginadas, cursor.

## Decisiones de Fase 1

- Contratos como dataclasses frozen con validación propia (`tdb_contracts`, `SCHEMA_VERSION = 1`). Rechazan campos desconocidos y claves de contraseña.
- `connections.toml` contiene `[[environments]]` y `[[connections]]`. Las carpetas son el campo `folder`.
- `kind = "proxy"` es un relay local que hace `CONNECT` SOCKS5 sin autenticación (v1). El driver recibe el mismo endpoint local que con ssh.
- Driver MySQL/MariaDB con `PyMySQL`. `KILL QUERY` usa una segunda conexión.
- `Connection.database` opcional y `SCHEMA_VERSION = 2`; `config` migra v1 a v2. En PostgreSQL, `list_tables` y `describe` tratan `database` como esquema.
- PostgreSQL: SELECT en 2 viajes con cursor emitido a mano en un pipeline (psycopg `ServerCursor` usaba 7).
- Python fijado a 3.14 con `uv python pin`; `requires-python` sigue en `>=3.12`.

## Decisiones de Fase 2

- `sqlglot==30.33.0` (fijado) clasifica el AST; el separador de sentencias es propio. Ambigüedad léxica entre dialectos, `Command`, `None` o error de parseo cuentan como `UNCLASSIFIED`.
- Comentarios ejecutables de MySQL/MariaDB (`/*!50000 ... */`, `/*M!...*/`) se desenvuelven para clasificar: `sqlglot` los descarta.
- Guard: `UNCLASSIFIED` toma la acción más severa configurada (piso `confirm`, `block` en `read_only`); destructivos sin regla toman piso `confirm`; `read_only` es lista permitida de lecturas puras; un script toma el máximo de sus sentencias; claves de política desconocidas son error.
- El driver rechaza multi-sentencia por protocolo (PostgreSQL en pipeline, MySQL sin `MULTI_STATEMENTS`) y ofrece `read_only` de sesión como defensa en profundidad, no como límite de seguridad.
- Límites conocidos: predicados indecidibles (`id > 0`), funciones con efectos dentro de un `SELECT` (`pg_terminate_backend`, `SLEEP`) y cuerpos de procedimientos almacenados. El límite real de escritura es un rol de solo lectura en la BD.

## Decisiones de Fase 3

- `session` es la única ruta de la UI hacia el driver: `plan()` pasa por `sqlparse` y `guard`; `run()` exige confirmación exacta, re-evalúa el guard y envía `Statement.text` sentencia por sentencia. La `tui` solo importa `tdb_session`, `tdb_config` y `tdb_contracts` (lo verifica una prueba con `ast`).
- `textual[syntax]==8.2.8`. Atajos universales `f5`, `ctrl+e` y `f6`; `ctrl+enter` y `cmd+enter` dependen de la terminal (ver `docs/terminal.md`).
- Copia bajo tmux con `tmux load-buffer -w -` (el OSC 52 no llega con `set-clipboard external`).
- Cancelar el prompt de contraseña lanza `PasswordCancelled`; `open_session` responde `ConnectCancelled`, que la tui muestra como aviso y no como error.
- MySQL/MariaDB: cerrar un resultado sin leer drena `fetch_size + 1` filas y solo hace `KILL` si sigue sin agotarse (antes abría una conexión por sentencia: 357 ms contra 50 ms).
- La puerta corre con `pytest -n auto` (7 s en lugar de 74 s).
- Hasta la Fase 4 cada conexión pide la contraseña en un modal (`secrets=None`).

## Decisiones de Fase 4

- `importer` lee los XML con `defusedxml`. Ensayo en seco por defecto; `--apply` escribe con `.bak` y no sobrescribe sin `--merge`. Un `authType` ausente en `sshConfigs.xml` es `KEY_PAIR`; `OPEN_SSH` usa `~/.ssh/config`. Si no existe `policies.toml`, crea uno por ambiente (producción con `write = "confirm"`).
- Las contraseñas de DataGrip no son importables. El modal de la tui ofrece «Recordar en el llavero»; `session` guarda tras llegar a READY y emite `SecretSaved` o `SecretNotSaved`. `open_session(secrets=None)` usa el llavero del sistema y cae al diálogo si no hay backend.
- `keymap.toml`: `[keys] accion = ["ctrl+enter", "f5"]`; `config` valida sintaxis, acciones y conflictos con línea; la tui valida los nombres contra Textual, cae a defaults ante un error y recarga en caliente.
- Pruebas sensibles al tiempo real llevan el marcador `timing` y corren solas, en serie.

## Funcionamiento por servicio

### config
- Archivos: `connections.toml`, `keymap.toml`, `policies.toml`, `settings.toml`.
- Valida contra los contratos. Errores con línea y campo.
- Carpetas anidables y reordenables.

### secrets
- `get/set/delete(ref)` sobre keyring. Fallback a prompt en cada conexión si no hay keyring.
- Nunca escribe en logs ni historial.

### tunnel
- Abre `ssh -N -L local:host:puerto` como subproceso, con `ExitOnForwardFailure`, `ServerAliveInterval`.
- Soporta `ProxyJump` y SOCKS5 (`-D`).
- Puerto local libre automático, salud del túnel, reconexión con backoff, cierre limpio.
- Pasa passphrase por `SSH_ASKPASS` o agente, nunca por argumentos.

### driver
- Interfaz: `connect`, `list_databases`, `list_tables`, `describe`, `execute(stmt, cursor_mode)`, `cancel`, `close`.
- MySQL/MariaDB: `PyMySQL` o `mysql-connector`. PostgreSQL: `psycopg` 3. MongoDB: `pymongo` (Fase 5).
- Cancelación real: `KILL QUERY` por una segunda conexión en MySQL/MariaDB y `cancel_safe` de psycopg 3 en PostgreSQL (no necesita contraseña ni permisos SQL).
- Resultados con cursor del servidor, paginados. Nunca carga todo en memoria.
- Una conexión de sesión por pestaña (variables de sesión, transacciones).

### sqlparse
- Parser propio de sentencias, con `sqlglot` o `sqlparse` para clasificar.
- Respeta strings, comentarios (`--`, `#`, `/* */`), `DELIMITER`, `$$` en PostgreSQL, CTE.
- Salida: lista de `Statement` con rango en el texto (para resaltar la que corre).
- Detecta: `DELETE/UPDATE` sin `WHERE`, `SELECT` sin `WHERE` ni `LIMIT`, `DROP`, `TRUNCATE`, `ALTER`, múltiples sentencias, `WHERE 1=1`.

### guard
- Entrada: `Statement` + `Environment`. Salida: acción.
- Ejemplo (`policies.toml`; el ambiente enlaza la política por nombre en `connections.toml`):
  ```toml
  schema_version = 3
  [policies.production]
  read_only = false
  delete_without_where = "block"
  update_without_where = "block"
  drop = "block"
  truncate = "block"
  ddl = "confirm_typing_name"
  select_without_where_or_limit = "confirm"
  write = "confirm"
  [policies.local]
  delete_without_where = "confirm"
  ```
- Si el parser no puede clasificar una sentencia, aplica la acción más estricta del ambiente (falla cerrado).
- Los bloques multi-sentencia se evalúan una por una antes de ejecutar nada.

### history
- SQLite local: fecha, conexión, ambiente, sentencia, filas, tiempo, resultado.
- Búsqueda en el TUI. Sirve de auditoría de producción.

### importer
- Lee `dataSources.xml` y `dataSources.local.xml`, crea carpetas y túneles.
- Mapea `group` -> carpeta/ambiente, `driver-ref` -> motor, SSH -> `tunnel`.
- No importa contraseñas: pregunta una vez y guarda en keyring.
- Reporte de lo importado y de lo ignorado.

### tui
- Layout: árbol lateral (carpeta, conexión, BD, tabla, columnas), pestañas de editor, panel de resultados, barra inferior con atajos.
- Barra de estado con conexión, ambiente (color), transacción, tiempo.
- Editor: `TextArea` de Textual con resaltado SQL, selección con mouse, menú contextual de clic derecho (copiar, pegar, cortar, ejecutar selección).
- Ejecución: selección, o sentencia bajo el cursor, o todo el script. En un worker aparte. Progreso, `Esc` cancela, reporte por sentencia, política al fallar (parar, continuar, rollback).
- Resultados: tabla paginada, ordenar, filtrar, copiar celda o fila, exportar CSV y JSON.
- Paleta de comandos `ctrl+p`.
- Compatibilidad: la tecla `cmd+enter` depende de la terminal. Documentar la configuración y ofrecer alternativa (`ctrl+e`).

## Fases

| Fase | Contenido | Criterio de salida |
|---|---|---|
| 1 | `config`, `secrets`, `tunnel`, `driver` (MySQL, PostgreSQL) | `SELECT` por túnel SSH desde un script de prueba |
| 2 | `sqlparse`, `guard` | Matriz de políticas verde, incluidos casos de evasión |
| 3 | `tui` mínima: árbol, editor, `ctrl+enter`, resultados | Abrir conexión, ejecutar selección y ver tabla |
| 4 | `importer`, atajos personalizables | Las 30 conexiones de DataGrip importadas |
| 5 | `history`, autocompletado, exportar, diff de esquema, `EXPLAIN`, MongoDB | Historial buscable, diff Develop vs Production |
| 6 | Empaquetado (`pipx`/`uv`), Mac, docs de uso | Instalación limpia en Linux y Mac |

Cada fase se entrega con pruebas, evals y README actualizado en el mismo commit.

## Pruebas y evals

**Puerta** (locales, determinísticas, menos de 2 s, sin red ni Docker):
- `sqlparse`: `;` en strings, comentarios, `DELIMITER`, `$$`, CTE, `DELETE` con subconsulta, mayúsculas y minúsculas mezcladas.
- `guard`: matriz completa ambiente x tipo de riesgo x acción, falla cerrado.
- `config`: TOML válido e inválido, migraciones de esquema.
- `importer`: fixture de DataGrip con contraseñas censuradas.
- `tunnel`: comando `ssh` construido correctamente (sin abrir red).

**Evals** (Docker con MySQL y PostgreSQL, antes de deploy y nocturnos):
- Script de 5000 sentencias contra BD remota simulada con latencia: termina, reporta por sentencia, UI sin congelar.
- Cancelación a mitad de ejecución: la query se mata en el servidor.
- Caída del túnel durante una consulta: error claro, reconexión.
- `SELECT` de millones de filas: memoria acotada.
- Umbral de aprobación definido por eval y registrado en cada corrida.

**Resultado medible principal:** un script largo sobre BD remota termina sin congelar la UI y con reporte por sentencia. Es el fallo de DBeaver que originó el proyecto.

## Riesgos

| Riesgo | Mitigación |
|---|---|
| Guardia evadido por SQL creativo | Parser real, falla cerrado, pruebas de evasión |
| `cmd+enter` no llega en algunas terminales | Alternativa documentada, atajos personalizables |
| Clic derecho bajo tmux | Probar en tu terminal, documentar `mouse on` |
| Contraseñas filtradas | keyring, redacción en logs, prueba que busca secretos en el historial |
| MongoDB no es SQL | `sqlparse` y `guard` se aplican solo a SQL. MongoDB tiene su propio clasificador (`deleteMany({})`, `drop`) en Fase 5 |
| Textual y mouse en terminales raras | Validar en la terminal de uso diario antes de la Fase 3 |

## Libs candidatas (a confirmar con búsqueda al iniciar cada fase)

- UI: `textual`.
- SQL: `sqlglot` o `sqlparse` (comparar mantenimiento al iniciar Fase 2).
- Drivers: `PyMySQL`, `psycopg[binary]`, `pymongo`.
- Secretos: `keyring`.
- Config: `tomllib` (lectura) y `tomli-w` (escritura).
- Pruebas: `pytest`, `pytest-asyncio`. Evals con `testcontainers` o `docker compose`.
- Calidad: `ruff`, `pre-commit` con las pruebas de puerta.

## Reglas del proyecto

Ver `CLAUDE.md` en la raíz.

## Decisiones Fase 5 (cerrada)
- Historial en SQLite+FTS5 con redacción que falla cerrado; tecla `f9` (`ctrl+h` es Backspace en muchas terminales).
- Exportación en streaming por páginas del cursor (memoria constante); cancelación sin archivos residuales.
- Diff de esquema sobre `SchemaSnapshot` del driver; no normaliza casts de defaults PG ni renombres.
- Autocompletado con catálogo en caché; las cargas se serializan porque la sesión rechaza operaciones concurrentes (`SessionBusy`), y un `SessionBusy` no marca la clave como fallida.
- PG no expone SQLSTATE al conectar: el driver lo deduce del mensaje (`28P01`) para detectar contraseña rotada.
- MongoDB pasa a la Fase 5b.

## Decisiones Fase 6 (cerrada)
- Un solo wheel `tdb` con los 14 paquetes (`only-include` + `sources`), comandos `tdb` y `tdb-import`. Cada servicio sigue con su carpeta y pruebas; el empaquetado es pegamento de raíz.
- `scripts/install_check.sh` instala el wheel en un venv vacío fuera del repo y arranca la tui headless. CI en Linux y Mac; los evals con Docker no corren en CI.

## Decisiones Fase 5b (cerrada)
- `Engine.MONGODB`, sin campo URI (llevaría contraseña). `mongoparse` propio y estricto: no evalúa JavaScript; lo desconocido es UNCLASSIFIED (falla cerrado). `sqlparse` rechaza MongoDB con `ValueError`.
- El driver interpreta el texto con su propio intérprete (lista cerrada de métodos y de `runCommand`) y decide `read_only` con su análisis, no con `Statement.kind`. Cancelación: `comment` único + `$currentOp` + `killOp`. Sin transacciones.
- Sin diff de esquema para MongoDB. EXPLAIN solo en `find`/`aggregate` de lectura.
- El driver amplía columnas por página; NDJSON/JSON exportan todo y CSV falla cerrado si aparecen columnas nuevas.
- `Session.statements()` clasifica sin registrar historial (EXPLAIN no deja BLOCKED falsos).
