<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Documentación del servicio session: capa sin UI que orquesta secrets, tunnel, driver, sqlparse y guard. -->
# session

Capa sin UI entre la `tui` y los servicios de bajo nivel. Es la **única ruta autorizada hacia el driver** y falla cerrado: no existe método público que ejecute SQL sin pasar por `plan()` + `run()`, y la `Session` real no expone el driver.

Contrato público: `tdb_session/api.py` (tipos, eventos, `Session` Protocol). La implementación está en `_session.py`; `open_session` es la única fábrica.

## API

```python
from tdb_session import open_session, Scope, Confirmation, OnFailure

session = open_session(
    connection,
    environment,
    policy,
    secrets=None,  # None = llavero del sistema (SecretStore())
    password_prompt=None,
    on_event=None,
    tunnel_factory=make_tunnel,
    driver_factory=open_driver,
    fetch_size=1000,
    connect_timeout=10.0,
    recorder=None,  # Callable[[HistoryEntry], None], p. ej. HistoryStore.record
    clock=None,  # Callable[[], datetime]; por defecto datetime.now(UTC)
)  # bloquea hasta READY
plan = session.plan(script, Scope.CURSOR, cursor=pos)
handle = session.run(plan, Confirmation(plan.plan_id, "production"), on_failure=OnFailure.STOP)
result = handle.wait()  # RunFinished; los eventos llegan por on_event
session.close()
```

`open_session` es bloqueante: la `tui` la llama desde un worker. Lanza `ConnectFailed` (mensaje sin credenciales, sin encadenar la excepción original) si:

- `policy.name != environment.policy` o `connection.environment != environment.name`;
- falta la contraseña (hay `secret_ref`, no hay valor y no hay `password_prompt`);
- falla el túnel o el driver. Todo lo ya abierto (túnel, driver) se cierra siempre.

Cancelación (`ConnectCancelled`, subclase de `ConnectFailed`): si `password_prompt` lanza `PasswordCancelled`, `open_session` lanza `ConnectCancelled("conexión '<id>' cancelada por el usuario")` con `__cause__` apuntando a la `PasswordCancelled`. No se abre túnel ni driver, se emite `StateChanged(CLOSED)` y no se registra ningún error. Cualquier otra excepción del prompt, o un valor que no sea `str`, sigue siendo `ConnectFailed` (mensaje con el nombre del tipo, sin encadenar). Quien capture `ConnectFailed` sin distinguir sigue funcionando.

`tunnel_factory(connection, passphrase, *, on_event)` y `driver_factory(connection, password, endpoint, *, read_only, connect_timeout, autocommit)` son inyectables (por defecto `make_tunnel` y `open_driver`).

### Llavero por defecto

Con `secrets=None`, `open_session` crea un `SecretStore()` del llavero del sistema (lectura y escritura). Si no hay backend (`SecretsUnavailable`) no es un error: se cae al prompt, y «Recordar» emite `SecretNotSaved`. El parámetro interno `store_factory` (por defecto `SecretStore`) permite inyectar otro constructor en pruebas; si la fábrica lanza, se actúa como sin llavero. El llavero real nunca se toca en pruebas.

### Contrato del prompt y «Recordar»

`password_prompt()` devuelve `str` o `PasswordAnswer(value, remember=False)` (su `repr` oculta el valor). Al cancelar debe lanzar `PasswordCancelled`, nunca devolver `""`. Un `str` equivale a `remember=False`.

Con `remember=True` la contraseña se guarda con `connection.secret_ref` **después** de que la conexión llegue a `READY` (si falla, no se guarda nada) y se emite `SecretSaved(ref)` tras `StateChanged(READY)`. Se emite `SecretNotSaved(reason)` (motivo fijo, sin el secreto, la sesión sigue abierta) cuando:

- la conexión no tiene `secret_ref`;
- la contraseña es vacía;
- el llavero no está disponible;
- `SecretStore.set` falla (el motivo lleva solo el nombre del tipo de error).

No se guarda ni se emite nada si la contraseña vino del llavero, si el prompt devolvió `str` o `remember=False`. `reconnect()` reutiliza el secreto en memoria y no vuelve a guardar.

### Secuencia de apertura

1. Contraseña: `secrets.get(connection.secret_ref)` si hay referencia. Sin valor o con `SecretsUnavailable` se usa `password_prompt()` (`""` significa sin contraseña). Con referencia y sin ninguno de los dos: `ConnectFailed`. Sin referencia y sin prompt se conecta sin contraseña y el servidor decide. La passphrase ssh no tiene prompt.
2. Passphrase ssh: solo con túnel ssh, del almacén con la referencia `tdb/<connection.id>-ssh`; si no existe, `None` (agente ssh).
3. Túnel (si `kind != none`): `open()` devuelve el endpoint; los eventos del túnel se reenvían como `TunnelEvent(kind, message)`.
4. Driver: `driver_factory(..., read_only=policy.read_only, autocommit=True)`.
5. Eventos `StateChanged`: `CONNECTING`, `READY`, `RUNNING`, `LOST`, `CLOSED`.

### TLS y proxy con credenciales (contrato v6)

`establish` falla cerrado: con `tls.mode != disabled` el driver debe confirmar el cifrado (`tls_info()`); si no, cierra todo y lanza `ConnectFailed`. Con `tunnel.proxy.user` la contraseña se lee del llavero con `proxy.secret_ref` y viaja como segundo argumento de `tunnel_factory` (junto a la passphrase ssh, que ocupa el mismo lugar); si falta, `ConnectFailed("falta la contraseña del proxy SOCKS5...")` sin abrir nada (no se usa el `password_prompt`, que es de la base de datos). Se redacta con `scrub` en cualquier mensaje y se borra al cerrar.

## Edición de filas (`preview_edits` y `apply_edits`, P5)

```python
from tdb_session import Confirmation, ConfirmationRequired, EditFailed, PlanRejected

sql = session.preview_edits(change_set)  # tuple[str, ...]: SQL/mongosh exacto, SOLO para mostrar
try:
    result = session.apply_edits(change_set)  # EditResult(applied, statements, elapsed)
except ConfirmationRequired as need:  # política: confirm o confirm_typing_name
    result = session.apply_edits(change_set, Confirmation(need.plan_id, typed))
```

- `apply_edits` es bloqueante (la `tui` la llama desde un worker) y pasa por el guard como una sentencia sintética por cambio (`UPDATE`/`INSERT`/`DELETE`, riesgo `write`; nunca se parsea el texto). Una escritura con la clave completa no es «sin WHERE». `read_only` y `block` lanzan `PlanRejected` y dejan una entrada `blocked` en el historial.
- Confirmación: con `confirmation=None` y política `confirm`/`confirm_typing_name` lanza `ConfirmationRequired` (subclase de `PlanRejected`; trae `plan_id`, `action`, `confirm_text` = nombre del ambiente). Se reintenta con el MISMO `ChangeSet` y `Confirmation(plan_id, typed)`; el id sale del mismo contador que los planes de `run()` y sirve una sola vez. Otra confirmación o un texto distinto: `PlanRejected`. `use_database` y `close` la invalidan.
- El driver aplica todo en una transacción con consultas parametrizadas (ver `services/driver/README.md`). Cada cambio debe afectar 1 fila; si no, o si el servidor falla: rollback y `EditFailed` (`index` del cambio, mensaje con la clave, sin credenciales). `ConnectionLost` pasa la sesión a `LOST` como en `list_tables`; con otra operación o ejecución en curso: `SessionBusy`.
- `preview_edits` es puro (no usa el driver ni lanza `SessionBusy`); un cambio no editable (MongoDB: campo `$x`/`a.b`, entero de más de 64 bits) lanza `EditFailed`.
- Historial: UNA entrada por ChangeSet (`completed`, `failed`, `cancelled` o `blocked`), con el SQL mostrado, cada valor recortado a 80 caracteres, secretos de la sesión fuera (`scrub`) y la redacción de `tdb_history` (`redacted=True` si cambió el texto). `kind` es el del conjunto si es uniforme y `other` si es mixto; `rows_affected` = cambios aplicados.
- MongoDB: un cambio es atómico; varios exigen conjunto de réplicas, si no `EditFailed` sin aplicar nada. El driver no deja editar con una transacción manual abierta (`EditFailed`).
- Efectos para la tui: `apply_edits` cierra el cursor de resultados abierto del driver (como `describe`): recargar la rejilla después. `cancel()` entre cambios hace rollback (`EditFailed`, historial `cancelled`). No se escribe `declined` si el usuario rechaza la confirmación. Con 5000 cambios hay 5000 viajes al servidor (sin pipeline) y la entrada de historial puede ser grande.
- Pruebas: `tests/test_session_edits.py` (10 casos con sabotajes verificados: sin recorte, sin redacción y sin registrar `blocked` rompen la puerta).

## Probar conexión (`test_connection`)

```python
from tdb_session import TestResult, test_connection

result = test_connection(
    connection,
    password=None,  # valor del formulario; None = llavero (solo lectura) o prompt; "" = sin contraseña
    proxy_password=None,  # ídem para el proxy SOCKS5
    read_only=False,  # flag de la política del formulario (PgBouncer rechaza opciones de arranque)
    secret_store=None,  # None = SecretStore() del sistema (solo get)
    prompt=None,
    timeout=10.0,
)  # bloqueante: la tui lo llama desde un worker; nunca lanza por fallos de conexión
# TestResult(ok, version, latency_ms, tls, error)
```

Usa las mismas rutas que `open_session` (`_open.establish`: TLS, túnel ssh o proxy, secretos), con el `read_only` indicado, y ejecuta la sonda del driver (`SELECT VERSION()`, `SHOW server_version`, `buildInfo`). `latency_ms` es el viaje de la sonda; `tls` es el cifrado negociado (`TLSv1.3, verify_full`) o `None` sin TLS; `error` va redactado (sin contraseñas). No registra historial, no emite eventos de sesión, no guarda estado ni contraseña, no toca la configuración ni escribe el llavero. Corre en un hilo con tope de `timeout` s ("tiempo agotado"; el cierre tras abandonar va en otro hilo para no esperar a un driver bloqueado); túnel y driver se cierran siempre: al terminar, ante excepción, tras el tiempo agotado (los cierra el hilo al liberarse) y ante cancelación o excepción en la espera (se relanza). `test_connection.__test__ = False` evita que pytest lo recoja al importarlo.

## Plan, confirmación y ejecución

`plan(script, scope, *, start, end, cursor)` no toca el driver:

| Scope | Qué parsea |
|---|---|
| `SELECTION` | solo `script[start:end]`; los `start/end` de cada `Statement` se desplazan al offset del script. `end=None` es el final. Rango inválido: `ValueError`. |
| `CURSOR` | el script completo; elige la sentencia que contiene `cursor` (el rango incluye su extremo final) o la anterior más cercana. Antes de la primera sentencia o script vacío: plan vacío. `cursor` fuera del script: `ValueError`. |
| `ALL` | todas las sentencias. |

`statements(script, scope=Scope.ALL, *, start=0, end=None, cursor=0) -> tuple[Statement, ...]` es la vía **solo de selección** (EXPLAIN, elegir sentencia bajo el cursor): segmenta y clasifica con el mismo código que `plan()` y devuelve lo mismo que `plan().statements`, pero no crea `RunPlan`, no reemplaza el último plan, no consume `plan_id`, **no escribe en el historial** (ni BLOCKED) y no exige estado `READY`; solo falla con `SessionClosed` si la sesión está cerrada. No evalúa el guard y no sirve para ejecutar: `run()` solo acepta planes de `plan()`. Quien va a ejecutar debe seguir usando `plan()`.

**Cadenas PREPARE (MySQL y MariaDB).** Tras elegir el alcance, `plan()` y `statements()` pasan las sentencias elegidas por `tdb_sqlparse.resolve_prepared`: en un `SET`/`PREPARE`/`EXECUTE` cerrado y contiguo, el `EXECUTE` queda con los riesgos de lo que de verdad puede correr (ver `services/sqlparse/README.md`). Solo cuenta lo que está dentro del alcance: con `CURSOR`, o con una selección que no incluya el origen, el `EXECUTE` sigue `unclassified`. El texto enviado no cambia.

Cada plan lleva su `ScriptDecision` del guard y un `plan_id` único y creciente por sesión. Plan vacío = `ALLOW` sin decisiones (y `run()` lo rechaza). La sesión recuerda **solo el último plan emitido**.

`run(plan, confirmation=None, *, on_failure=STOP) -> RunHandle` rechaza con `PlanRejected`, sin que nada llegue al driver, cuando:

- el plan no es el objeto que esta sesión emitió por última vez (ajeno, viejo o falsificado: se compara por identidad, no por `plan_id`);
- el plan está vacío o bloqueado;
- **re-evaluación**: `run()` vuelve a correr el guard sobre las sentencias del plan con el `environment` y la `policy` actuales de la sesión (no confía en la decisión guardada). Si la acción actual es más severa que la del plan, o es `BLOCK`, o la política ya no corresponde al ambiente, rechaza;
- `CONFIRM`/`CONFIRM_TYPING_NAME` sin `Confirmation` del mismo `plan_id`;
- `CONFIRM_TYPING_NAME` con `confirmation.typed != plan.confirm_text`: comparación exacta, sin strip ni mayúsculas.

Antes de eso valida el estado: `SessionClosed` si está cerrada, `SessionBusy` si hay ejecución u operación en curso, `PlanRejected` si está `LOST`.

La ejecución corre en un hilo propio, **una sentencia a la vez, enviando exactamente `Statement.text`**. Eventos por sentencia: `StatementStarted(run_id, index, total, statement)` (`index` base 0) y `StatementFinished(..., report, result)`, y al final `StateChanged(READY)` seguido de `RunFinished(status, reports, message)` (exactamente uno por ejecución). `report.elapsed` sale del cursor del driver; `report.error` va redactado con los secretos de la sesión; `rows_affected` es `None` si el driver no da un conteo `>= 0`. `report.warnings` (contrato v7) toma `cursor.warnings` del driver, pasa por la misma redacción de secretos que `error` y `clean_warnings` (máx. 20 textos de 200 caracteres, sin controles), y llega igual en `StatementFinished.report` y `RunFinished.reports`. Limitación: el historial NO guarda las advertencias ni su recuento (`HistoryEntry` y el esquema SQLite de `history` no tienen el campo).

### Resultados

`result` es un `ResultCursor` solo si la sentencia devolvió columnas. Antes de cada sentencia se cierra el resultado anterior (una sola conexión: el driver lo exige), así que solo queda abierto el resultado de la **última sentencia ejecutada**, y solo si tiene columnas. Con `ROLLBACK` el `commit()` final también cierra ese último resultado: su `fetch` falla claro. `fetch` lanza `SessionClosed` si la sesión se cerró, y `SessionError` si se perdió o se reconectó.

### Políticas de fallo

| `on_failure` | Comportamiento |
|---|---|
| `STOP` | para en la primera falla; `FAILED`. |
| `CONTINUE` | sigue, reporta todas; `FAILED` si alguna falló, `COMPLETED` si ninguna. |
| `ROLLBACK` | si no hay transacción hace `begin()` antes de la primera; ante falla `rollback()` y para; al terminar bien `commit()`. Cancelar con transacción propia hace `rollback()`. Si el usuario ya estaba en transacción no se toca, salvo `rollback()` ante falla. Cualquier cancelación en este modo da `CANCELLED`. |

**Dependencias de una cadena.** En `run()`, antes de enviar cada sentencia, si falló otra de la que depende (`tdb_sqlparse.prepared_dependencies`: `SET` -> `PREPARE` -> `EXECUTE`, también en cadenas sin resolver) la ejecución se aborta aun con `CONTINUE`: `FAILED`, mensaje «la sentencia N de T falló y la M depende de ella (...)», y las no enviadas quedan `CANCELLED` en el historial. Sin esto el servidor correría un valor o una sentencia preparada anterior. Un fallo del que nada depende (p. ej. del propio `EXECUTE`) no detiene el script.

Límite: el DDL de MySQL/MariaDB confirma implícitamente, así que `ROLLBACK` no deshace `CREATE`/`ALTER`/`DROP` ni lo anterior a ellos. PostgreSQL sí tiene DDL transaccional.

### Cancelación y conexión perdida

- `handle.cancel()` y `session.cancel()` activan una bandera propia (el cancel del driver es inocuo si cae entre sentencias) y llaman `driver.cancel()`. Se revisa antes de cada sentencia: se ejecutan como máximo la que estaba en curso. `QueryCancelled` y cualquier error con la bandera activa dan `CANCELLED`, no `FAILED`.
- `ConnectionLost`: la sesión pasa a `LOST` (evento antes de `RunFinished`), la ejecución termina `FAILED` con un mensaje claro y nada se reintenta solo. Con `LOST` solo sirven `plan()`, `reconnect()` y `close()`.
- `reconnect()` (desde `READY` o `LOST`; `SessionBusy` si hay ejecución) cierra driver y túnel y los reabre con el mismo secreto en memoria. Una conexión `READY` reconectada pierde su transacción abierta. Si falla vuelve a `LOST` y se puede reintentar.

## Historial (Fase 5)

Con `recorder` (p. ej. `HistoryStore.record`) la sesión registra **exactamente una `HistoryEntry` por sentencia y por intento**, en orden de ejecución. Sin `recorder` no se registra nada. `ts` es UTC ISO-8601 con `Z` (microsegundos); `text` es el `Statement.text` exacto; `kind`, `risks` y `tables` salen de la sentencia; `action` es la del guard para esa sentencia (`plan.decision.decisions[i]`); `confirmed` es verdadero cuando el plan exigía confirmación y la `Confirmation` fue válida.

| Situación | Entradas |
|---|---|
| `run()` ejecuta | una por sentencia: `COMPLETED`, `FAILED` (con `error` redactado), `CANCELLED` (cancelada en curso). Las que no llegaron al driver por STOP, cancelación, pérdida de conexión o fallo del `begin()` quedan `CANCELLED` con un error fijo, sin SQL. Se registra al terminar cada sentencia, antes de `StatementFinished`. |
| `plan()` devuelve un plan bloqueado | una `BLOCKED` por sentencia, en `plan()`, sin ejecutar nada. |
| `run()`/`export()` rechazados por bloqueo de la re-evaluación | una `BLOCKED` por sentencia (con la acción actual). |
| El mismo plan bloqueado y varios `run()` | una sola vez (se recuerda el `plan_id` registrado). |
| `record_declined(plan)` (el usuario canceló el diálogo) | una `DECLINED` por sentencia y por llamada. Plan ajeno o viejo: `PlanRejected`; cerrada: `SessionClosed`; plan vacío o bloqueado: no hace nada. |
| `plan()` no bloqueado sin ejecutar, o `run()` rechazado por confirmación faltante | nada (es preparación o un intento que la tui resuelve con `record_declined`). |
| `export()` | una entrada por el export (`COMPLETED` con `rows_affected`, `FAILED` o `CANCELLED`). |

**La auditoría no bloquea la operación.** Si el `recorder` lanza (`HistoryError`, `OSError`, lo que sea) la ejecución, el plan o el export siguen y se emite `HistoryFailed(reason)` por cada entrada perdida; `reason` lleva solo el nombre del tipo de la excepción, nunca el SQL ni el mensaje. El `recorder` se llama serializado (un lock propio, nunca el de la sesión) y desde el hilo de ejecución. El consumidor de eventos puede agrupar los `HistoryFailed`.

Límites: con `OnFailure.ROLLBACK` las sentencias ya terminadas siguen `COMPLETED` aunque un fallo posterior deshaga la transacción (la entrada se escribió al terminar la sentencia). Un `commit()` final fallido no cambia las entradas ya escritas.

## Exportar (Fase 5)

`session.export(plan, confirmation, *, path, fmt, overwrite=False) -> RunHandle`. Pasa por las mismas barreras que `run()` (plan ajeno o viejo, vacío, bloqueado, confirmación faltante o inexacta, re-evaluación del guard, `SessionBusy`/`SessionClosed`/`LOST`) y además exige **una sola sentencia** de tipo `SELECT` u `OTHER` (`SHOW`, `EXPLAIN`...); si no, `PlanRejected`. Si la sentencia no devuelve columnas, el export falla sin dejar archivo.

Un hilo ejecuta la sentencia con un cursor propio y alimenta `tdb_export.export_pages` con páginas de `fetch_size` filas hasta `has_more` falso. Eventos: `StateChanged(RUNNING)`, `ExportProgress(run_id, rows)` por página, `ExportFinished(run_id, path, rows, bytes, seconds, error)`, `StateChanged(READY|LOST)` y `RunFinished`. `handle.wait()` devuelve un `RunFinished` con un `StatementReport` (`rows_affected` = filas exportadas).

- `handle.cancel()` cancela el driver y `export_pages`; no queda archivo parcial ni temporal.
- Destino existente sin `overwrite`: falla antes de enviar la sentencia (`FAILED`, `ExportFinished.error`). `ConnectionLost` deja la sesión en `LOST`. Los errores van redactados.
- No usa `formula_guard` (el archivo reproduce el dato exacto); la `tui` decide si hace falta para hojas de cálculo.

## Esquema (Fase 5)

`session.schema_snapshot(database=None)` delega en `driver.schema_snapshot(database)` con los mismos controles que `list_tables`: `SessionBusy` con ejecución en curso, error claro con `LOST`/`CLOSED`, `ConnectionLost` pasa la sesión a `LOST`. Es metadato: no genera historial.

## Tablas (Fase 7.3)

Para el árbol de esquema y la vista de datos de la tui. Lógica de texto en `_table.py`.

- `table_info(table, database=None) -> TableDetail` y `table_ddl(table, database=None) -> str` van por `_op` (`SessionBusy`, `SessionClosed`, error claro en `LOST`, `ConnectionLost` pasa la sesión a `LOST`). `TableDetail` (exportado desde `tdb_session`) es un `TableSchema` más `kind` e `is_view`. PostgreSQL: `database` es el esquema. Cierran el cursor de resultados que el driver tenga abierto (como `describe`): la paginación de un resultado en curso muere. No generan historial ni tocan el plan.
- `select_table_sql(table, database=None, *, where="", order_by="", limit=200, offset=0) -> str`, `count_rows_sql`, `truncate_table_sql`, `drop_table_sql` y `drop_view_sql` (todos `(nombre, database=None) -> str`) son **texto puro**: no tocan el servidor, no lanzan `SessionBusy` ni fallan en `LOST`; solo `SessionClosed`. No ejecutan nada: la tui debe pasar el texto por `plan()`/guard como cualquier sentencia.
- `limit=None` omite `LIMIT` (SQL) y `.limit()` (MongoDB) para una exportación completa; exige `offset=0` (MySQL no admite `OFFSET` sin `LIMIT`) y conserva el resto de validaciones. Sin `where`, el guard lo marca `select_without_where_or_limit`.
- `truncate_table_sql`: `TRUNCATE TABLE <tabla citada>` (MongoDB: `db.getCollection("t").deleteMany({})`). `drop_table_sql`: `DROP TABLE <tabla citada>`; `drop_view_sql`: `DROP VIEW <vista citada>`; en MongoDB ambos dan `db.getCollection("n").drop()` (una vista es una colección). Mismo citado y mismas validaciones de nombre que el `SELECT`; el texto se re-parsea como UNA sentencia (SQL con el mismo centinela que `where`; MongoDB con `parse_mongo_plan`, op `delete_many`/`drop` con escritura). Riesgos que ve el guard: `truncate`+`ddl`+`write`; `drop`+`ddl`+`write`; MongoDB `deleteMany({})` = `delete_without_where`+`write`. No ejecutan nada: la confirmación la pide el guard al pasar por `plan()`.
- `list_schemas(database=None) -> list[str]` va por `_op` como `list_tables`. PostgreSQL: esquemas de la base ACTIVA con USAGE, sin `pg_*` ni `information_schema`, alfabéticos (incluye `public`); si `database` no es la activa lanza `DatabaseError` («cambia de base con use_database primero») sin llegar al servidor. MySQL/MariaDB y MongoDB: `[]` (el árbol no tiene nivel de esquema).
- PostgreSQL, esquema vs base: `session.database` es el nombre de la base; el parámetro `database` de `list_tables`, `list_views`, `describe`, `table_info`, `table_ddl`, `schema_snapshot`, `select_table_sql`, `count_rows_sql` y `truncate/drop_*_sql` es el ESQUEMA (`None` = `current_schema()`, nombre sin calificar). `select_table_sql` cita `"esquema"."tabla"` con `quote_pg` en cada parte. Árbol: `list_schemas()` y luego `list_tables(esquema)`, nunca `list_tables(session.database)`.
- `list_views(database=None) -> list[str]` va por `_op` como `list_tables` (`SessionBusy`, `SessionClosed`, error en `LOST`, `ConnectionLost` pasa a `LOST`). `list_tables` devuelve SOLO tablas (desde esta versión: antes MySQL/MariaDB y PostgreSQL mezclaban las vistas); las vistas salen por `list_views` (PostgreSQL incluye materializadas; MongoDB, colecciones tipo view).
- Formato: `SELECT *\nFROM <tabla citada>\n[WHERE ...]\n[ORDER BY ...]\nLIMIT n[ OFFSET m]` con cada cláusula en su línea (un `--` final en `where` no se come el `LIMIT`). `OFFSET` solo si es mayor que 0. Citado: MySQL/MariaDB con backticks duplicados, PostgreSQL con comillas dobles duplicadas, `base.tabla` si hay `database`. MongoDB: `db.getCollection("t").find(<where>).sort(<order_by>).skip(m).limit(n)` (`db.getSiblingDB("d").getCollection(...)` con base; `find({})` sin filtro; `skip` siempre, también con 0); el nombre se escapa como cadena JSON (`quote_mongo`).
- Validación (`ValueError`): nombre de tabla o base vacío, con NUL, de más de 128 caracteres o con sustitutos sueltos; MongoDB además rechaza colección que empieza con `$` y base inválida (las reglas del intérprete del driver); `limit` entero (no `bool`) de 1 a 100000; `offset` entero de 0 a 1 000 000 000; `where`/`order_by` deben ser texto sin NUL y de a lo sumo 262 144 caracteres (se les quita el espacio de los extremos).
- `where`/`order_by` SQL: se concatenan tal cual. Se rechazan si dejan de ser UNA sentencia: se arma el texto, se le pega `\n;\nSELECT 1` y se pasa por el mismo `parse_script` que usa `plan()`; debe salir exactamente `[el texto, el centinela]`. Un `;` fuera de cadenas y comentarios, o un comentario o cadena sin cerrar (que se tragaría el `LIMIT`), rompen esa igualdad. Un comentario `--` o `#` final SÍ se acepta (cada cláusula va en su línea, el `LIMIT` sobrevive). Límite: en MySQL/MariaDB un `\'` dentro de una cadena es ambiguo para el separador (depende de `NO_BACKSLASH_ESCAPES`), se rechaza igual que lo trataría `plan()`; usar `''`. Cada fragmento se valida solo para nombrar al culpable en el mensaje. No se rechaza por `UNCLASSIFIED` ni por riesgos: eso lo decide el guard al ejecutar. En MongoDB el texto completo se re-interpreta con el intérprete estricto del driver (`parse_mongo_plan`): debe ser un `find` de ESA colección y base, sin escritura, solo con `filter`/`sort`/`skip`/`limit` y con el `limit`/`skip` pedidos (un `where` como `{}).hint(...` o `{}); db.x.drop(` se rechaza).
- `count_rows_sql` da `SELECT COUNT(*) FROM <tabla>` (sin `WHERE` falso): el análisis lo marca `select_without_where_or_limit`, así que un guard que confirme ese riesgo en producción pedirá confirmación. MongoDB: `db.getCollection("t").countDocuments({})`.
- Evals: `uv run python services/session/evals/run_table_evals.py`. `part_schemas` (300 casos por motor): `list_schemas` con base activa hostil; PostgreSQL rechaza otra base sin llegar al driver, los demás delegan; sabotaje en `tests/test_session_schemas.py`. Semilla fija; por motor (MySQL, MariaDB, PostgreSQL, MongoDB) al menos 300 nombres hostiles aceptados (comillas, backticks, `;`, `--`, `/*`, `$$`, `%s`, saltos de línea, U+2028, `\x7f`, unicode, emoji, nombres de 128 caracteres) y los rechazos (NUL, vacío, 129 caracteres, base inválida). El SQL se re-parsea con sqlglot (dialecto del motor): el nombre y la base deben salir idénticos, el `LIMIT` y el `OFFSET` pedidos deben sobrevivir, y `sqlparse` debe ver una sola sentencia `SELECT` sin riesgos; MongoDB se re-interpreta con `parse_mongo_plan` (colección, base, `limit`, `skip`, `sort`) y `tdb_mongoparse` (una sentencia, sin riesgos). Cada caso intenta además un `where`/`order_by` con `; drop table x`, cadena o comentario sin cerrar (debe rechazarse). Umbral 100 %. También `truncate_table_sql`/`drop_table_sql`/`drop_view_sql` con ≥300 nombres hostiles por motor: sqlglot debe ver el mismo nombre y base y `sqlparse`/`mongoparse` una sola sentencia con el riesgo exacto (`truncate`, `drop`, `delete_without_where`), y `limit=None` no deja `LIMIT`. Sabotajes ejecutables en la puerta (`tests/test_session_table_evals.py`): no duplicar backticks, `TRUNCATE` con el verbo de `DROP`, `limit=None` que deja `LIMIT`, no duplicar comillas dobles, no escapar en MongoDB, desactivar la validación del `where` o permitir claves extra en el `find` hacen fallar el eval.

## Filtrar por selección (`filter_condition`, P7)

`column_type` es `Column.type_name` del resultado y decide la comparación: `FLOAT` de MySQL/MariaDB se compara como `CONCAT(col) + 0e0` (el valor mostrado no iguala al de 32 bits; esa condición no usa índice), `JSON` de MySQL como `CAST(col AS CHAR)`, `BIT` como número, `json`/`jsonb` de PostgreSQL como `col::jsonb` (el texto del servidor, `JsonText`, se usa tal cual) y `bytea` como binario. Los intervalos se rechazan: PostgreSQL compara intervalos normalizados (`1 mon` = `30 days` = `720:00:00`), así que una igualdad traería también filas con otro valor mostrado.

```python
where = session.filter_condition("estado", ["nuevo", None], base=filtro_actual)
sql = session.select_table_sql("pedidos", where=where)  # se ejecuta por plan()/guard
```

`filter_condition(column, values, *, base="") -> str` devuelve el texto COMPLETO del campo WHERE (sin `WHERE`). Es puro: no toca el servidor ni lanza `SessionBusy`; sí `SessionClosed`. Rechaza con `FilterRejected` (subclase de `SessionError`; nombra columna y tipo, nunca un valor).

| Motor | Salida | Con `base` |
|---|---|---|
| MySQL/MariaDB | `` `c` = 'x' ``, `` (`c` IN (1, 2) OR `c` IS NULL) `` | `(base) AND condición` |
| PostgreSQL | `"c" = 'x'` (el `database` de `select_table_sql` sigue siendo el esquema) | `(base) AND condición` |
| MongoDB | `{"c": {"$in": [...]}}` (`null` dentro de `$in`: también halla el campo ausente) | `{"$and": [base, condición]}` |

- Sin repetidos, máximo 1000 valores distintos contando NULL; lista vacía, `str`/`bytes` en lugar de lista, nombre de columna vacío, de más de 128 caracteres o con caracteres de control o invisibles: error. MongoDB además rechaza columnas que empiezan con `$` o contienen `.`.
- Literales (ver `services/driver/README.md`): no dependen de `sql_mode` ni de `standard_conforming_strings`.
- Tipos: `None`, `bool`, `int`, `float`, `Decimal`, `str`, `bytes`, `datetime`, `date`, `time`, `timedelta`, `UUID` (MongoDB: además `ObjectId` y `Binary`; sin `date`, `time` ni `timedelta`).
- Se rechaza: arreglos de PostgreSQL (`ArrayText`; los de enums y tipos de usuario llegan como texto y sí se comparan); un `JsonText` fuera de una columna `json`/`jsonb`; listas, diccionarios (salvo en esas columnas) y cualquier otro tipo; NaN e infinito; decimales con exponente mayor que 1000; texto no Unicode; NUL en PostgreSQL; texto `0x...` en minúsculas y longitud par (así muestra la cuadrícula un binario, y compararlo como texto filtraría otra cosa; también cae un texto legítimo con esa forma, p. ej. una dirección hexadecimal); MySQL: texto que es un objeto o lista JSON (una columna JSON no lo iguala; MariaDB sí lo acepta) y fechas u horas con zona (MySQL/MariaDB); MongoDB: texto JSON de objeto o lista (así llegan los anidados), `MinKey`, `MaxKey`, `Timestamp(...)`, enteros fuera de 64 bits y fechas con microsegundos.
- MongoDB: la cuadrícula muestra varios tipos como texto, así que se buscan el texto y su gemelo: 24 hex (`ObjectId`, en cualquier campo), UUID canónico (`UUID`), fecha ISO con `+00:00` (`ISODate`) y número en la forma exacta de `Decimal128` (`NumberDecimal`, que en MongoDB también iguala enteros y dobles del mismo valor).
- `base` SQL se rechaza si fuera de comillas tiene `--`, `/*`, `;`, `#` (MySQL/MariaDB) o `$` (PostgreSQL), si hay paréntesis o corchetes desbalanceados, o una comilla sin cerrar o cuyo final cambie según el servidor trate la barra invertida como escape (usar `''`). `base` MongoDB debe ser exactamente un documento para el intérprete del driver. El resultado se valida con `select_table_sql`; cada filtro sucesivo anida un nivel (MongoDB admite unas decenas).
- Límites no verificados contra servidores reales: `FLOAT` de MySQL/MariaDB no iguala su valor mostrado; `DECIMAL` o `BIGINT` comparados con texto en MySQL/MariaDB pueden convertirse a doble (pierde precisión con más de 15 a 17 cifras); una columna `JSON` de MySQL con escalares no iguala el texto; las igualdades siguen la colación del servidor (mayúsculas, espacios finales); en MongoDB una columna con arreglos iguala por elemento y `Regex` almacenados no igualan su texto.
- Pruebas: `tests/test_session_filter.py`. Eval sin red (4000 valores y 4000 filtros previos por motor, umbral 100 %): `uv run python services/session/evals/run_filter_evals.py`.

## Contraseña guardada que rota (Fase 5)

Si la contraseña vino del llavero y el driver falla por **autenticación** (`ConnectError` con `code` 1045 o 1698, o `sqlstate` `28000`/`28P01`; nunca por texto), y hay `password_prompt`: se emite `StoredPasswordRejected(ref)`, se pide la contraseña **una vez** y se reintenta **una vez** (el túnel se reabre). Con `remember=True` y `READY` se sobrescribe el valor del llavero (`SecretSaved`). Si el segundo intento falla, o el prompt lanza (`PasswordCancelled` da `ConnectCancelled`), se cierra todo como antes con un `ConnectFailed` sin credenciales. No preguntan: fallos que no son de autenticación (host caído, timeout, túnel, base inexistente), la contraseña que ya venía del prompt, ni `reconnect()`. Sin `password_prompt` el error es el de siempre.

`forget_password(connection, *, store_factory=SecretStore) -> bool` borra el secreto de `connection.secret_ref` del llavero del sistema: `True` si había uno, `False` si no había, no hay referencia o el llavero no está disponible (nunca lanza).

Gestor de conexiones (llavero):

- `store_password(ref: str | SecretRef, value: str, *, secret_store=None) -> None`: guarda `value` bajo `ref` (`tdb/<id>`, también `tdb/<id>-proxy` y `tdb/<id>-ssh`). `secret_store` inyectable (por defecto `SecretStore()` del sistema). Lanza `SecretStoreError` (subclase de `SessionError`) si la referencia no cumple `SecretRef`, el valor no es `str`, está vacío o contiene NUL, o el llavero no está disponible o falla; en todos los casos no escribe nada y el mensaje nunca incluye el valor (se redacta con `scrub`, sin encadenar la excepción del backend).
- `has_password(ref, *, secret_store=None) -> bool`: solo lectura; `False` si no hay valor, la referencia es inválida o no hay llavero (nunca lanza).
- `forget_password` acepta además un `SecretRef` o un `str` (p. ej. `connection.tunnel.proxy.secret_ref`). `open_session` y `test_connection` leen la contraseña del proxy con `proxy.secret_ref`, así que lo guardado con `store_password` con esa referencia se usa tal cual.

## Base activa (Fase 7.1)

- `database: str | None` (propiedad, sin red): con sesión viva es `driver.current_database()`; si no (LOST/CLOSED o driver sin respuesta), la última elegida (`use_database` o `USE`) o la de `Connection.database`; `None` si no hay o si quedó desconocida tras un `USE`.
- `use_database(name)` va por `_op`: `SessionBusy` con ejecución en curso, `SessionClosed`, y con transacción abierta `DatabaseError("no se puede cambiar de base con una transacción abierta")` sin llegar al driver. El nombre nunca se concatena a SQL: lo valida el driver (`InvalidDatabaseName`) y lo envía por la API del motor (`select_db`, `dbname=`).
- Errores: `DatabaseError(SessionError)` para nombre inválido, base inexistente o sin permiso; el mensaje sale con las contraseñas enmascaradas y nada cambia (ni `database`, ni el último plan, ni eventos). `ConnectionLost` y `DriverClosed` se propagan tal cual (la pérdida pasa la sesión a LOST como en las demás operaciones).
- Éxito: `database == name`, se emite `DatabaseChanged(database)` (exportado desde `tdb_session`) y se **invalida el último plan** (un `run()` con un plan hecho antes del cambio lanza `PlanRejected`; hay que volver a llamar a `plan()`). La sesión no guarda esquema ni resultados propios, así que no hay más estado que limpiar; la tui debe refrescar su árbol de esquema al recibir el evento.
- `reconnect()` reabre en la última base elegida (pasa `database=` al `driver_factory` solo si hubo un cambio). Si esa base desapareció, la reconexión falla con `ConnectFailed`.
- `list_databases()` devuelve TODAS las bases visibles, también las de sistema (`information_schema`, `mysql`, `admin`...); filtrar es cosa de la tui.

### `USE` dentro de un script

Cada `USE x` (MySQL/MariaDB) o `use x` (MongoDB) que termine bien en `run()` o `export()` actualiza `database` y emite `DatabaseChanged(nombre)` antes de su `StatementFinished`, de la sentencia siguiente y de `RunFinished`. Se emite en cada `USE`, aunque la base sea la misma. `session` no lee el texto: usa el `database_switch` que informa el driver (en MySQL/MariaDB, la respuesta del servidor a `SELECT DATABASE()`).

- Igual que `use_database`, invalida el último plan y la confirmación de edición pendiente. `reconnect()` reabre en esa base.
- El rollback (`OnFailure.ROLLBACK` o manual) no revierte la base: el servidor tampoco.
- Un `USE` que falla no cambia nada ni emite.
- Si no se puede determinar la base: `database` es `None`, se emite `DatabaseChanged(None)`, la sentencia lleva el aviso en `report.warnings` y `RunFinished.message` lo repite. El script sigue (el servidor sí aplicó el `USE`). `reconnect()` no reabre ninguna base anterior: usa `Connection.database` y emite `DatabaseChanged` con la base real. `use_database` también la recupera.
- Si la conexión cae al preguntar: la ejecución termina `FAILED`, la sesión pasa a `LOST` y la base queda desconocida.
- El historial no guarda la base por sentencia (`HistoryEntry` no tiene el campo).

## Resto del Protocol

`list_databases`, `list_tables`, `schema_snapshot`, `describe`, `table_info`, `table_ddl`, `use_database`, `begin`, `commit`, `rollback` pasan por una sola vía: `SessionBusy` con ejecución en curso. `in_transaction` y `read_only` (la bandera de la política que recibió el driver) son propiedades. `close()` es idempotente: cancela la ejecución en curso (y espera hasta 5 s), cierra cursor, driver y túnel, borra la contraseña y la passphrase de la sesión y emite `CLOSED`. También es context manager. Todo el estado mutable va tras un `RLock`; el lock **nunca** se mantiene durante llamadas al driver, al túnel ni a `on_event`.

## Seguridad

- Contraseña y passphrase viven como `Secret` y se revelan solo al llamar a las fábricas; no van a logs, eventos ni mensajes (se redactan con `tdb_secrets.redact`). `ConnectFailed` se lanza fuera del `except` para no encadenar la excepción original.
- Los logs (`tdb_session`, nivel debug) no incluyen texto SQL ni exc_info.
- Borrar el secreto en `close()` suelta la referencia; Python no puede sobrescribir la cadena en memoria.
- `on_event` se llama desde el hilo de ejecución; si lanza una excepción se ignora.
- Si el consumidor llama a `close()` desde `on_event` en el hilo de ejecución, no se bloquea (no se une a sí mismo).

## Límites

- Una ejecución a la vez por sesión; el cancel puede dejar pasar una sentencia si cae justo antes de que el driver empiece (el driver ignora cancels sin consulta en curso).
- Un plan sigue siendo válido tras ejecutarse (se puede reejecutar mientras sea el último); cada `run()` pide su confirmación.
- Las sentencias de transacción escritas por el usuario dentro del script (`BEGIN`, `COMMIT`) no se interpretan.
- `connection.environment` debe ser el nombre del ambiente recibido (desviación aditiva respecto al enunciado).

## Pruebas y evals

`test_session_probe.py` (21 casos) y `test_session_probe_evals.py` (propiedad aleatoria de 200 escenarios con semilla fija: túnel x TLS x etapa de fallo; todo recurso cerrado, llavero sin escrituras, errores sin secretos, TLS no confirmado y proxy sin contraseña rechazados; 4 sabotajes que deben romperla) cubren `test_connection` y el falla cerrado de `establish`.

```
uv run pytest services/session -q                      # puerta: fakes inyectados, sin red, < 2 s por prueba
uv run python services/session/evals/run_database_evals.py  # use_database: 360 casos (120 por motor, drivers reales con servidores falsos, nombres hostiles), umbral 100 %
uv run python services/session/evals/run_evals.py      # eval determinístico, umbral 100 %, agrega a evals/results.jsonl
```

Base activa: `tests/test_session_database.py` (puerta) y `evals/run_database_evals.py`. Sabotajes ejecutables en la puerta: actualizar `database` antes de confirmar el cambio y quitar el `scrub` hacen fallar eval y prueba respectivamente.

El eval corre con driver falso y latencia simulada (sin dormir): 700 escenarios aleatorios de historial (scripts, políticas, confirmaciones, `on_failure`, recorder sano, que lanza, intermitente o ausente, planes bloqueados, declinados y cancelados: una y solo una entrada por sentencia intentada, outcome coherente con lo que llegó al driver, ejecución idéntica con y sin recorder, sin secretos), 200 aperturas aleatorias de la contraseña que rota (pregunta solo ante autenticación, una vez, un solo reintento, remember sobrescribe), 400 aperturas aleatorias de «Recordar» (prompt `str`/`PasswordAnswer`, llavero ok/caído/`set` falla, `secret_ref` presente/ausente, conexión ok/falla: cuándo se guarda, qué evento sale y que el secreto nunca aparece en eventos, errores ni logs), 3000 combinaciones aleatorias de scripts, ambientes, políticas y confirmaciones (ninguna sentencia llega al driver sin permiso del guard y confirmación exacta), 300 aperturas con fallos en cada paso, un script de 5000 sentencias bajo las 3 políticas y con cancelación, y el latido del hilo consumidor (`< 50 ms`).

Eval de integración (necesita Docker, no corre en la puerta; `-p tdb_evals_plugin` desde `scripts/evals`):

```
PYTHONPATH=scripts/evals uv run pytest -p tdb_evals_plugin services/session/evals/integration -m eval
```

`test_session_prepared_eval.py` corre una migración idempotente dos veces por la sesión real en MySQL y MariaDB (la columna se agrega una sola vez; el humo corre solo MySQL).

`test_session_eval.py` cubre los 3 motores por túnel ssh, cancelación de `SLEEP`/`pg_sleep`, caída del bastión con `reconnect()` y 5000 sentencias con 50 ms de latencia (toxiproxy). `scripts/evals/run_evals.sh` aún no incluye esta carpeta; `TDB_EVAL_SCRIPT_STATEMENTS` reduce el script largo.

## Efecto en la tui

La `tui` captura `ConnectCancelled` antes que `ConnectFailed`: cancelar el diálogo de contraseña cierra el intento en silencio (aviso neutro, sin notificación de error) y la conexión queda sin sesión. Un `ConnectFailed` que no sea `ConnectCancelled` se muestra como error.
