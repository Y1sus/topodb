<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Documentación del servicio driver: acceso a MySQL, MariaDB, PostgreSQL y MongoDB con cursores del servidor. -->
# driver

Una conexión de sesión por `Driver` (variables de sesión y transacciones viven ahí). Resultados paginados con cursor del servidor: nunca se carga un resultado completo en memoria. Solo depende de `tdb_contracts`: el llamador entrega la contraseña y el endpoint ya resueltos (no importa `secrets` ni `tunnel`).

| `Connection.engine` | Librería | Cursor de resultados | Cancelación |
|---|---|---|---|
| `mysql`, `mariadb` | PyMySQL | `SSCursor` (sin búfer) | `KILL QUERY <id>` por segunda conexión |
| `postgresql` | psycopg 3 | `DECLARE`/`FETCH` explícitos en pipeline | `Connection.cancel_safe()` |
| `mongodb` | pymongo 4 | cursor del servidor con `batchSize = fetch_size` | `$currentOp` + `killOp` por `comment` |

## API

```python
from tdb_driver import open_driver

drv = open_driver(
    conn,
    password,
    endpoint=("127.0.0.1", 40123),
    connect_timeout=10.0,
    autocommit=True,
    database=None,  # None usa conn.database
    connect_factory=None,
    read_only=False,
)
with drv:
    cur = drv.execute(Statement("SELECT * FROM t", StatementKind.SELECT), fetch_size=1000)
    page = cur.fetch()  # QueryResult; has_more y cursor (id opaco) mientras queden filas
    while page.has_more:
        page = cur.fetch()
    cur.close()  # idempotente; también `with cur:`
```

- `endpoint=(host, puerto)` sustituye a `conn.host/conn.port` (túnel). Sin él se usa la conexión.
- `database`: el argumento explícito gana; si es `None` se usa `conn.database` (contrato v2); si ambos son `None`, el motor elige la base por defecto.
- `connect_factory(**kwargs)` inyectable para pruebas. Recibe `host, port, user, password, database, connect_timeout, autocommit, read_only` y devuelve una conexión DB-API. Se usa también para la conexión de cancelación (MySQL) y para `use_database` (PostgreSQL).
- `read_only=True` (propiedad `Driver.read_only`): defensa en profundidad, ver "Una sentencia por ejecución y read_only".
- `Driver`: `server_info()`, `list_databases()`, `list_schemas(database=None)`, `list_tables(database=None)` (solo tablas), `list_views(database=None)`, `describe(table, database=None) -> list[Column]`, `schema_snapshot(database=None) -> SchemaSnapshot`, `table_info(table, database=None) -> TableDetail`, `table_ddl(table, database=None) -> str`, `use_database(name)`, `current_database()`, `execute(stmt, *, params=None, fetch_size=1000)`, `cancel()`, `begin()`, `commit()`, `rollback()`, `in_transaction`, `ping()`, `close()` (idempotente, context manager).
- `execute` ejecuta `stmt.text` tal cual (el guard actúa antes). `params` es opcional y siempre se vincula con `%s` en ambos motores; sin `params` el texto no se interpola (un `%` en un `LIKE` es seguro).
- `Cursor`: `columns`, `rowcount` (`None` si el motor no lo sabe: los `SELECT` siempre), `elapsed` (segundos hasta el primer resultado), `fetch(n=None)`, `close()`, `has_more`, `closed`.
- Sentencias sin resultado (INSERT, DDL): `columns == ()`, `rowcount` poblado, `fetch()` devuelve una página vacía.
- `Cursor.warnings` (contrato v7): tupla de advertencias del servidor de esa sentencia, redactadas con `_scrub` (contraseña y rutas TLS) y acotadas por `tdb_contracts.clean_warnings` (máx. 20 de 200 caracteres). `rowcount` es el recuento de filas afectadas. MySQL/MariaDB: solo en sentencias sin resultado y solo si `warning_count > 0` se ejecuta `SHOW WARNINGS` (`Nivel código: mensaje`); si falla, queda un texto genérico con el contador. Los `SELECT` no llevan advertencias porque en modo sin búfer el contador llega al final del resultado. PostgreSQL: el `add_notice_handler` de la conexión guarda los `NOTICE` y `WARNING` (no `INFO`, `LOG` ni `DEBUG`) emitidos durante la sentencia (`NIVEL: mensaje`, máx. 20), sin consultas extra. MongoDB: `writeConcernError` de la respuesta de escrituras (`updateOne/Many`, `replaceOne`, `deleteOne/Many`; `rowcount` = modificadas + upserted o borradas); `matchedCount` queda en la fila resumen.
- Un cursor activo por driver: ejecutar otra sentencia, hacer commit/rollback o consultar metadatos cierra el anterior.
- Funciones puras: `quote_mysql(name)`, `quote_pg(name)`, `quote_mongo(name)` (cadena mongosh entre comillas dobles; escapa `\`, `"` y control), `check_table_name(name)`, `parse_mongo_plan(text)`, `to_stable(value)`.

## Decisiones

### Cursores del servidor y paginación
- Cada página pide a lo sumo `fetch_size` filas por llamada al motor (`fetch(n)` con `n > fetch_size` junta varios bloques). Memoria acotada a una página más una fila.
- `has_more` es exacto: si la página sale llena se lee 1 fila adelantada y se guarda. Nunca hay una página vacía de relleno ni un `has_more` falso en múltiplos exactos.
- `cursor` es un id opaco por cursor (`cur-<12 hex>`), `None` cuando ya no quedan filas. Al agotarse, el cursor libera el recurso del servidor solo.
- MySQL/MariaDB: `SSCursor` no tiene búfer; un resultado incompleto bloquea la conexión. Al cerrar un cursor con filas sin leer (caso normal: la capa session ejecuta la sentencia N+1 sin leer la N) primero se drenan y descartan, en la misma conexión, hasta `fetch_size + 1` filas en bloques de a lo sumo 1000 (ya viajan en el stream: 0 viajes y 0 conexiones). Solo si el resultado sigue sin agotarse se manda `KILL QUERY` por una segunda conexión (PyMySQL drenaría millones de filas si no). Antes cada cierre sin leer abría una conexión (`Connect` + `SET NAMES` + `KILL` + `Quit`): con 50 ms de latencia 7.2 viajes por sentencia; ahora 1.01 (50.5 ms) y 0 `KILL` (`Com_kill`) en 200 sentencias. Limitación: si el servidor tarda en producir filas (p. ej. `SELECT SLEEP(1) FROM t`), el drenado espera esas filas en lugar de matar de inmediato; `cancel()` sigue matando al instante.
- PostgreSQL: `DECLARE ... CURSOR` solo existe dentro de una transacción y el cursor con nombre de psycopg (`ServerCursor`) no funciona en modo pipeline. El driver emite el SQL a mano: en autocommit manda `BEGIN`, `DECLARE tdb_<hex> NO SCROLL CURSOR WITHOUT HOLD FOR <texto>` y `FETCH FORWARD <fetch_size>` en un solo pipeline; la primera página llega en ese viaje y queda en un búfer del cliente. Si la primera página no llena `fetch_size`, el resultado está agotado y el `COMMIT` (que cierra el cursor) viaja en el mismo cierre del pipeline. `in_transaction` no cuenta la transacción implícita. Dentro de una transacción del usuario no se abre otra y el cursor se cierra con `CLOSE`. Cerrar a medias una consulta implícita hace `ROLLBACK`.
- Viajes de red medidos con 50 ms de latencia (PostgreSQL 16): `SELECT` pequeño 2 viajes (p50 ~101 ms; antes 7 viajes, ~354 ms), `INSERT`/DDL 1 viaje (~54 ms), MySQL 1 viaje (~51 ms). Cada página siguiente es 1 `FETCH` de a lo sumo `fetch_size` filas. Se usa `prepare=False` para que psycopg no inserte un `PREPARE` tras 5 repeticiones.
- PostgreSQL usa cursor del servidor solo para `SELECT/VALUES/TABLE/WITH` sin `INSERT/UPDATE/DELETE/MERGE`. El resto (DML, DDL, `SHOW`, `EXPLAIN`, `WITH` que modifica) usa cursor normal: `rowcount` poblado y resultado en memoria del cliente (`RETURNING` de millones de filas no está acotado). Si `DECLARE` falla con `0A000` o `42601` en transacción implícita, se hace rollback y se reintenta con cursor normal. `PipelineAborted` se traduce a `QueryError`, nunca a `ConnectionLost`.
- Descartado `Cursor.stream()` de psycopg: mantiene `conn.lock` dentro del generador suspendido (reanudarlo o cerrarlo desde otro hilo bloquea o lanza `RuntimeError` al soltar el RLock), no fija el resultado ni las columnas cuando hay cero filas y falla con sentencias sin resultado. También descartado `ServerCursor` en pipeline (`NotSupportedError`).
- `elapsed` en PostgreSQL incluye la primera página (llega en el mismo viaje), así que un error de la consulta aparece en `execute`.

### Una sentencia por ejecución y read_only
- El guard juzga una sentencia a la vez, así que el driver no puede ejecutar texto con varias. Si lo hiciera, `UPDATE ..; DROP TABLE ..` pasaría el guard como UPDATE. Medido en servidores reales: psycopg usa el protocolo simple con `params=None`, `()` o `[]` y PostgreSQL ejecutaba las dos sentencias (la tabla desapareció).
- PostgreSQL: toda ejecución de `execute` (DML, DDL, `SELECT`, `SHOW`, `EXPLAIN`, el reintento tras el fallback de cursor) corre dentro de `conn.pipeline()`. La documentación vigente de psycopg 3 (context7, `docs/advanced/pipeline.rst` y `docs/basic/from_pg2.rst`) dice que en modo pipeline el cursor usa siempre `PQsendQueryParams` (protocolo extendido) y que "no se pueden ejecutar varias sentencias en la misma consulta"; fuera de pipeline y sin parámetros usa el protocolo simple, que sí las ejecuta (de ahí el hueco: `params=None`, `()` y `[]` iban por el protocolo simple y la tabla desapareció). El servidor rechaza con `42601 cannot insert multiple commands into a prepared statement`, que llega como `QueryError`. Sin regex ni parser propio: decide el servidor, así que `SELECT ';'`, `SELECT 1;`, `DO $$ ..; .. $$` y `CREATE FUNCTION` con `;` interno (una sola sentencia) ejecutan. También ejecutan en pipeline `VACUUM`, `CREATE INDEX CONCURRENTLY`, `CREATE/DROP DATABASE` y `DISCARD ALL` (cubiertos en el eval). La ruta del cursor (`DECLARE`) ya iba en pipeline. Elegido sobre vincular un parámetro vacío: depende de detalles internos de psycopg y es más frágil entre versiones. `ping`, `begin`, `list_databases` y el resto de metadatos son texto fijo del driver, sin entrada del usuario.
- Limitaciones del pipeline según la documentación: `COPY` no funciona (ya no se podía usar con el cursor del driver) y requiere libpq 14 o superior. Modo de falla: con libpq < 14 `_after_connect` comprueba `psycopg.capabilities.has_pipeline()` y la conexión falla con `ConnectError("se requiere libpq 14 o superior")`, en vez de ejecutar sin protección (falla cerrado).
- Viajes medidos con un proxy TCP de 50 ms por trayecto (PostgreSQL 16, p50 de 30 ejecuciones): `INSERT` 50.3 ms sin pipeline y 50.4 ms con pipeline (1 viaje en ambos casos, Parse/Bind/Execute/Sync van en una sola ráfaga); `SELECT` de una sentencia también igual. Por el driver el `SELECT` sigue en 2 viajes (script de 5000 sentencias: p50 101.3 ms, 2.03 viajes; MySQL 50.7 ms, 1.01 viajes), es decir, sin regresión. Los conteos con fakes están en `test_driver_pg_trips.py` y `test_driver_safety.py`.
- MySQL/MariaDB: nunca se activa `CLIENT.MULTI_STATEMENTS`. PyMySQL solo suma banderas con `client_flag` (no puede restarlas), así que la fábrica por defecto conecta con `defer_connect=True`, limpia el bit en `client_flag` y luego llama a `connect()`. Si una versión de PyMySQL lo incluyera en su default, igual se envía sin él. El servidor responde error 1064 a `SELECT 1; SELECT 2`. Esto cubre también la conexión de cancelación. Una `connect_factory` propia es responsabilidad del llamador.
- `read_only=True` es DEFENSA EN PROFUNDIDAD, no un límite de seguridad. MySQL/MariaDB: `SET SESSION TRANSACTION READ ONLY` justo después de conectar (error 1792 en escrituras; si el `SET` falla se cierra la conexión y se lanza `ConnectError`). PostgreSQL: opción de conexión `-c default_transaction_read_only=on` (sqlstate `25006`), que se reaplica solo porque `use_database` abre una conexión nueva con los mismos kwargs. Tras cada conexión el driver verifica con `parameter_status("default_transaction_read_only")` (PostgreSQL 14+; `SHOW` en versiones anteriores) que el valor sea `on`: si una `connect_factory` propia ignora `read_only`, falla con `ConnectError` en vez de aparentar protección (en `use_database` se conserva la conexión anterior). En MySQL/MariaDB el `SET` lo aplica el driver aunque la fábrica sea propia. El usuario puede revertirlo con `SET` (`SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE`, `SET default_transaction_read_only = off`, `START TRANSACTION READ WRITE`): el guard bloquea `SET` en ambientes `read_only` y el límite real es un rol de solo lectura en la base de datos.

### Cancelación
- `cancel()` es seguro desde otro hilo. Solo actúa si hay una operación en curso (`execute`, `fetch`, `close`); si no, no hace nada. La operación bloqueada lanza `QueryCancelled` y la conexión queda reutilizable.
- MySQL/MariaDB: segunda conexión (misma contraseña y endpoint) que ejecuta `KILL QUERY <thread_id>`; el id se captura al conectar. Error 1317 se mapea a `QueryCancelled`. En MySQL 8, `SELECT SLEEP(n)` interrumpido devuelve `1` sin error; como hubo una cancelación pedida durante `execute` y la sentencia produjo un resultado, el driver cierra el cursor y lanza `QueryCancelled` igual. Una sentencia sin resultado (DML) no se reporta como cancelada: pudo haberse confirmado.
- PostgreSQL: `Connection.cancel_safe()` (psycopg 3.2+). Elegido sobre `pg_cancel_backend(pid)` porque: no necesita contraseña ni permisos SQL (`pg_cancel_backend` exige el mismo rol o `pg_signal_backend`); usa el protocolo de cancelación con la clave secreta del backend, así que no hay riesgo de apuntar a otro pid reutilizado; abre su propia conexión con timeout y es seguro entre hilos según la documentación; funciona por el túnel porque usa el mismo host y puerto.
- La bandera de cancelación se reinicia al empezar cada operación: un `cancel()` sin nada en ejecución no hace nada y uno que llega justo tras terminar no contamina el siguiente `execute`.
- Carrera conocida: si `cancel()` llega antes de que el servidor empiece la consulta, no cancela nada; la interfaz puede reintentar. Tras cancelar en una transacción del usuario, PostgreSQL deja la transacción abortada: hay que hacer `rollback()`.
- `close()` con una consulta en curso cancela primero y espera hasta 5 s el bloqueo.
- Falla al cancelar: `CancelFailed` (sin credenciales).

### Tipos (`QueryResult.rows`)
Las filas son tuplas de valores JSON-serializables y estables (los de PostgreSQL compuestos son subclases de `str`):

| Origen | Salida |
|---|---|
| `None`, `bool`, `int`, `float`, `str` | igual (subclases se normalizan al tipo base; `ServerText` pasa intacto) |
| `Decimal` | `str` exacto (`"12.50"`) |
| `datetime`, `date`, `time` | `isoformat()` (con offset si tiene zona) |
| `timedelta` (TIME de MySQL/MariaDB) | `"[-]H:MM:SS[.ffffff]"`, horas sin tope |
| `interval` de PostgreSQL | `str`: el texto del servidor (`"1 year 2 mons -3 days 04:05:06.789"`), sin convertir |
| `json`, `jsonb` de PostgreSQL | `JsonText`: el texto exacto del servidor; `nested()` da dict, lista o escalar |
| arreglos de PostgreSQL (incluidos `interval[]` y `jsonb[]`) | `ArrayText`: `{a,NULL}` como lo escribe el servidor; `nested()` da la lista |
| `bytes`, `bytearray`, `memoryview` | `"0x"` + hex en minúsculas |
| `UUID` | `str` |
| `Enum` | su valor convertido |
| `dict`, `list`, `tuple` (nunca desde `json` ni arreglos de PostgreSQL) | dict (claves `str`) y lista, recursivo |
| `set`, `frozenset` | lista ordenada |
| cualquier otro (`ipaddress`, rangos, ...) | `str(valor)` |

`interval` (PostgreSQL): psycopg lo entregaría como `timedelta`, que cuenta cada mes como 30 días y cada año como 365 (`1 year 2 mons` se veía `10200:00:00`, otro valor, también al copiar, exportar o editar). `PgDriver._after_connect` registra en cada conexión (la inicial, la de `use_database` y la de una reconexión) los cargadores de `pg_loaders.py`; el de `interval` devuelve el texto del servidor. No tocan los adaptadores globales de psycopg. La cancelación (`cancel_safe`) no abre una sesión SQL ni lee filas.
- El texto sigue el `IntervalStyle` de la sesión (`postgres`, `postgres_verbose`, `sql_standard`, `iso_8601`). Antes, cualquiera distinto de `postgres` fallaba con `NotImplementedError`.
- Una edición devuelve ese texto como parámetro y el servidor lo vuelve a leer: se conserva el valor en los cuatro estilos. Límite: con `sql_standard`, un texto copiado (p. ej. un `INSERT`) y ejecutado en una sesión con otro estilo puede cambiar de signo (`-3 4:05:06` es todo negativo ahí; en `postgres` se lee `-3 days +04:05:06`).
- Se lee siempre en formato texto: el driver va por el protocolo extendido, que fija el formato incluso al hacer `FETCH` de un `DECLARE ... BINARY CURSOR` escrito por el usuario.
- Pruebas: `tests/test_driver_interval.py`. Eval real: `evals/integration/test_driver_interval_eval.py` (está en el humo).

#### `json`, `jsonb` y arreglos de PostgreSQL (`pg_loaders.py`)
psycopg los entregaba como dict y lista: la cuadrícula mostraba `{'a': 1}`, un `INSERT` copiado no era válido y los decimales largos de `jsonb` se redondeaban. Ahora la celda es `ServerText` (contrato): un `str` igual a `col::text`.

- Cubre `json`, `jsonb` y el arreglo de cada tipo integrado de `psycopg.postgres.types` (76). Los arreglos de enums, dominios y tipos de usuario o de extensiones ya llegaban como texto y siguen siendo `str` normal. Un dominio sobre `jsonb` llega como `JsonText`.
- `nested()` corre el cargador original de psycopg (con adaptadores aislados, para que los elementos de `jsonb[]` no salgan como texto) y `to_stable`: da lo mismo que antes se entregaba, también con la conexión ya cerrada. Se crea al leer el resultado, así que usa el `DateStyle` y la zona de ese momento. El lector se comparte entre las celdas; no hay un closure por celda. Si no puede leerlo (p. ej. un entero JSON de miles de cifras), devuelve el texto; antes ese resultado fallaba al cargar.
- `client_encoding = SQL_ASCII`: el texto se lee como UTF-8; si los bytes no lo son, la celda llega como `0x…` (igual que un texto en esa codificación) y la carga no falla.
- Para editar o insertar se pasa `str(valor)` (`Value` no admite subclases): el servidor vuelve a leer su propio texto.
- Las consultas internas de metadatos solo devuelven escalares.
- Convertir la celda con `str()` (o cortarla) pierde la clase: el filtro por selección la trataría como texto.
- Pruebas: `tests/test_driver_server_text.py`. Eval real: `evals/integration/test_driver_server_text_eval.py` (texto igual a `col::text`, `nested()` igual a psycopg, filtro por `jsonb` con decimal largo, edición e `INSERT` de ida y vuelta, `SQL_ASCII`, `use_database` y reconexión).

`Column.type_name`: en resultados es el nombre del tipo del protocolo (MySQL: `LONG`, `VAR_STRING`, `NEWDECIMAL`; PostgreSQL: `int4`, `varchar(20)`). Los tipos que psycopg no conoce (enums, compuestos y sus arreglos) llegan como oid: el driver pide el nombre con `format_type` solo para esos, una vez por oid y conexión, dentro de un savepoint si hay transacción; si la consulta falla queda el número. En `describe()` es el tipo SQL completo (`varchar(20)`, `numeric(10,2)`).

### Metadatos
- MySQL: `SHOW DATABASES`, `information_schema` con parámetros vinculados. `database=None` usa la base actual.
- `list_tables` excluye las vistas (`table_type <> 'VIEW'`); `list_views` usa `SQL_VIEWS`, siempre con la base vinculada (`%s`): MySQL/MariaDB `information_schema.tables` con `table_type = 'VIEW'`; PostgreSQL `pg_class` con `relkind IN ('v','m')` (vistas y materializadas del esquema); MongoDB, colecciones `type: view` (sin `system.*`).
- `list_schemas(database=None) -> list[str]`: PostgreSQL devuelve los esquemas de la base ACTIVA con `USAGE` (`pg_namespace` + `has_schema_privilege`), sin `pg_*` ni `information_schema`, en orden alfabético (incluye `public`); sin parámetros, nunca interpola. Si `database` no es la activa lanza `QueryError` («cambia de base con use_database primero»: una conexión PostgreSQL no consulta otra base). MySQL/MariaDB (esquema = base) y MongoDB devuelven `[]` sin consultar.
- PostgreSQL, esquema vs base: en `list_tables`, `list_views`, `describe`, `schema_snapshot`, `table_info` y `table_ddl` el parámetro `database` es el **ESQUEMA** (`None` = `current_schema()`); el nombre de la base es `current_database()`. Verificado: todas las consultas usan `COALESCE(%s::text, current_schema()::text)`, ninguna usa el nombre de la base como esquema.
- PostgreSQL: `list_tables(database)` y `describe(table, database)` interpretan `database` como **esquema** (una conexión PostgreSQL ve una sola base). `None` usa `current_schema()`. `use_database(name)` abre una conexión nueva a esa base (falla con transacción abierta; si la nueva no conecta, la anterior se conserva).

### Base activa (`use_database` / `current_database`)

Mismo contrato en los tres motores. `use_database(name)` nunca arma SQL con el nombre:

- Validación previa (sin tocar el servidor): texto no vacío, sin solo espacios, <= 64 caracteres, sin caracteres de control (NUL, `\n`, `\t`). Falla con `InvalidDatabaseName` (subclase de `StatementRejected`, `QueryError` y `ValueError`). Comillas, backticks, `;` y espacios internos son válidos y viajan como dato.
- MySQL/MariaDB: `connection.select_db(name)` (COM_INIT_DB) en la misma conexión; el `SET SESSION TRANSACTION READ ONLY` y el hilo de `KILL` siguen vigentes. Base inexistente o sin permiso: `QueryError` (1049, 1044...). Ya no se emite `USE`.
- PostgreSQL: conexión nueva con `dbname=name` y los mismos kwargs (host/puerto del túnel, usuario, contraseña, timeout, `autocommit`, `read_only`); la vieja se cierra solo si la nueva conectó y pasó la verificación de `read_only`. Fallo: `ConnectError` con la contraseña enmascarada y la conexión anterior intacta.
- MongoDB: cambia la base por defecto de las siguientes sentencias; no valida existencia (las bases se crean al escribir).
- Todos: con transacción abierta lanza `DriverError`; con el driver cerrado `DriverClosed`; una caída durante el cambio es `ConnectionLost`. Si falla, `current_database()` no cambia.
- `current_database()` no usa red: PostgreSQL lee `info.dbname`; MySQL/MariaDB devuelve la base inicial, la última elegida o la que dejó un `USE` ejecutado con `execute` (`None` si no hay o si tras el `USE` no se pudo leer); MongoDB devuelve la base por defecto efectiva (`test` si no se configuró).
- `list_databases()` devuelve TODAS las bases visibles (incluidas las de sistema en MySQL y MongoDB); filtrar es cosa de la tui.
- `USE` ejecutado con `execute`: el cursor trae `database_switch = DatabaseSwitch(database, lost)` (`None` en cualquier otra sentencia).
  - MySQL/MariaDB: solo si la primera palabra es `use` (cualquier mayúscula; salta espacios, comentarios `--`, `#`, `/* */` y entra en `/*! */` y `/*M! */`), tras el éxito se envía `SELECT DATABASE()` por la misma conexión y ese valor es la base. Ninguna otra sentencia hace viajes extra. Ante la duda se pregunta: el falso positivo solo cuesta la consulta. Si el `USE` falla no se pregunta ni cambia nada. Si la consulta falla o no devuelve nombre: `database=None`, `current_database()` es `None` y no se lanza (el `USE` ya se aplicó); si además cayó la conexión, `lost=True`. Permitido con transacción abierta (el servidor lo acepta y la transacción sigue).
  - MongoDB: `use x` informa el nombre que el propio driver aplica; sin red.
  - PostgreSQL no tiene `USE`.
  - Límite: otras formas de cambiar la base sin `USE` (p. ej. `DROP DATABASE` de la activa en MySQL) no se detectan.
- `describe` de una tabla inexistente lanza `QueryError`.
- Identificadores: MySQL con backticks duplicados (`USE` escapado), PostgreSQL con `psycopg.sql.Identifier`. NUL o vacío lanzan `ValueError`.

### Snapshot de esquema (`schema_snapshot`)
Para el diff Develop contra Production (`SchemaSnapshot` del contrato v4, sin tocarlo). Mapeo puro en `src/tdb_driver/schema.py`; el SQL vive en cada driver (`SQL_SCHEMA_*`).
- `database`: MySQL/MariaDB = la base (`None` = `DATABASE()`); PostgreSQL = el ESQUEMA (`None` = `current_schema()`), igual que `list_tables`/`describe`. `snapshot.database` trae el nombre resuelto por el servidor.
- Base o esquema inexistente (o invisible por permisos) lanza `QueryError` ("no existe"), no un snapshot vacío: un typo no debe parecer "todas las tablas faltan". Una base existente sin tablas da un snapshot vacío.
- Solo tablas base, sin vistas. MySQL: `BASE TABLE` y `SYSTEM VERSIONED` (MariaDB). PostgreSQL: `relkind` `r` y `p` (particionadas; las particiones también salen como tablas). Sin secuencias ni tablas foráneas.
- Consultas constantes, nunca una por tabla: MySQL/MariaDB 5 (`schemata`, `tables`, `columns`, `statistics`, `key_column_usage` + `referential_constraints`); PostgreSQL 5 (`pg_namespace`, `pg_class`+`pg_attribute`+`pg_attrdef`, `pg_index`, `pg_constraint` para PK y para FK). El nombre siempre va vinculado (`%s`), nunca en el texto SQL. No pasa por plan/guard (es metadato sin SQL del usuario), corre en la misma ruta que `list_tables`, funciona con `read_only` (solo `SELECT`), traduce errores como el resto y respeta `cancel()` y `ConnectionLost`. Si llega un `cancel()` entre dos consultas, se lanza `QueryCancelled` al terminar la que estaba en curso.
- Las consultas corren en autocommit una tras otra: un DDL concurrente puede dejar un snapshot mezclado. Es aceptable para un diff manual.
- Orden determinista: tablas, índices y claves foráneas por nombre; columnas por posición; columnas de índice, PK y FK por su posición en la clave. Las filas duplicadas o desordenadas no cambian el resultado.
- `type_name`: tipo completo (`varchar(120)`, `int unsigned`, `numeric(10,2)`; PostgreSQL con `format_type`, p. ej. `timestamp without time zone`). MariaDB lo reporta con ancho (`int(11)`), MySQL 8 sin ancho.
- `default`: texto tal cual del servidor (`None` si no hay). `''` y `'0'` no son `None`. MySQL/MariaDB no distinguen "sin default" de `DEFAULT NULL` en una columna nullable (equivalentes), ambos dan `None`; MariaDB devuelve el texto `NULL` y se normaliza a `None`. Limitación: en MySQL un `DEFAULT 'NULL'` (cadena) se ve igual que el texto del servidor y no se confunde porque solo MariaDB normaliza. En columnas generadas, `default` lleva la expresión de generación (el contrato no tiene otro campo; así un cambio de expresión aparece en el diff).
- `extra`: MySQL tal cual (`auto_increment`, `on update CURRENT_TIMESTAMP`, `DEFAULT_GENERATED`, combinados con espacio) con `VIRTUAL GENERATED` -> `generated` y `STORED GENERATED` -> `generated stored`. PostgreSQL: `identity always`, `identity by default`, `generated stored` (`generated virtual` en PG 18), vacío si nada.
- Índices: solo no primarios, con sus columnas en orden y `unique`. PostgreSQL: se excluye el que respalda la PK; los de constraint `UNIQUE` salen como `unique`; solo columnas clave (las `INCLUDE` no). Índice funcional: la columna es `(expresión)` con el texto que da el servidor (p. ej. `(lower(n::text))` en PG; en MySQL 8 el texto de `STATISTICS.EXPRESSION`). No se capturan prefijos de longitud, orden `DESC`, tipo (FULLTEXT/HASH), índices parciales (`WHERE`) ni invisibles.
- Claves foráneas: columnas y `ref_columns` emparejadas por posición; `on_delete`/`on_update` en mayúsculas (`CASCADE`, `SET NULL`, `RESTRICT`, `NO ACTION`, `SET DEFAULT`). En PostgreSQL se omiten las copias heredadas por particiones (`conparentid <> 0`, PG 11+). `ref_table` va sin calificar si está en la misma base o esquema y como `otra_base.tabla` si no.
- MariaDB se detecta por `get_server_info()` y usa la consulta de `statistics` sin la columna `expression` (no existe ahí).

### Una tabla: `table_info` y `table_ddl` (Fase 7.3)
Para el árbol de esquema y la vista de datos de la tui. Mapeo en `schema.py` (reutiliza `build_mysql_snapshot`/`build_pg_snapshot`) y DDL en `ddl.py`; SQL en cada driver (`SQL_TABLE_*`).
- `table_info` devuelve `TableDetail`, subclase de `TableSchema` (el contrato no se toca) con `kind` (`table`, `view`, `materialized view`, `foreign table`, `collection`) y la propiedad `is_view`. Las vistas salen con sus columnas, sin índices ni FK. Las consultas se acotan por nombre y van vinculadas (`%s`): MySQL/MariaDB 4 (`tables`, `columns`, `statistics`, `key_column_usage`), PostgreSQL 5 (esquema + columnas con `relkind` v/m/f/r/p, índices, PK, FK), MongoDB 1 `listCollections` con filtro `name` + muestreo de a lo sumo 100 documentos con tope de 10 s + índices. Nunca se lee el esquema entero.
- Inexistente o invisible: `QueryError`. Nombre vacío, con NUL, de más de 128 caracteres o con sustitutos Unicode sueltos: `ValueError` antes de tocar el servidor (también `database`; MongoDB además aplica `check_db_name`). Cierran el cursor activo, igual que `describe`.
- `table_ddl`: MySQL/MariaDB `SHOW CREATE TABLE` (también vistas) con el nombre citado y `params=None`: con `()` PyMySQL haría `query % ()` y un nombre con `%s` fallaría. PostgreSQL se sintetiza desde `table_info` (`CREATE TABLE` con tipos, `GENERATED ... AS IDENTITY`, `GENERATED ALWAYS AS (...) STORED`, `NOT NULL`, `DEFAULT`, `PRIMARY KEY`; `CREATE [UNIQUE] INDEX`; `ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY`) y las vistas con `pg_get_viewdef` (`CREATE [MATERIALIZED] VIEW`). MongoDB: JSON (`bson.json_util`, soporta Regex/Decimal128) con base, colección, tipo, opciones e índices completos.
- Límites del DDL de PostgreSQL: se pierde lo que el esquema no lleva (método y `WHERE`/`INCLUDE` de los índices, `CHECK`/`EXCLUDE`, nombre de la PK, particionado, colación, comentarios, permisos). Una columna de índice que empieza con `(` y termina con `)` es una expresión salvo que exista una columna con ese nombre. Un `serial` sale como `DEFAULT nextval(...)` sin crear la secuencia. En `ref_table` un punto se lee como `esquema.tabla` (misma convención del snapshot): una tabla del mismo esquema con punto en el nombre se cita mal en la FK.
- Eval: `uv run python services/driver/evals/run_table_evals.py` (900 casos con semilla fija: DDL de PostgreSQL con nombres hostiles re-parseado por sqlglot, que debe dar una sola sentencia por objeto, todas las columnas en orden y la PK exacta; `list_views`/`list_tables` con bases hostiles vinculadas (≥300 por motor, Mongo sin mezclar vistas y colecciones), y `table_info`/`table_ddl` en los 3 motores con nombres hostiles: parámetros vinculados intactos, `SHOW CREATE TABLE` citado y sin parámetros, JSON de MongoDB). Umbral 100 %. `part_schemas` (1200 casos): `list_schemas` con esquemas hostiles filtra internos y ordena, rechaza otra base sin consultar y devuelve `[]` en MySQL/MariaDB/MongoDB; sabotajes en `tests/test_driver_schemas.py` (sin filtrar internos, aceptar otra base). Sabotajes ejecutables en la puerta (`tests/test_driver_table_evals.py`): quitar el escape de comillas en el DDL o en MySQL, quitar la PK del DDL y pasar `()` a `SHOW CREATE TABLE`, interpolar la base en `list_views`, mezclar vistas en `list_tables` o en Mongo hacen fallar el eval.

### Transacciones
`begin()`, `commit()`, `rollback()`, `in_transaction` (MySQL: bandera `SERVER_STATUS_IN_TRANS` del servidor; PostgreSQL: `transaction_status`). `begin()` con transacción abierta lanza `DriverError`. Con `autocommit=False` en PostgreSQL, `begin()` fuerza el inicio con un `SELECT 1`.

`ping()` devuelve `True` sin tocar la red si hay una operación o un cursor abiertos (no destruye un resultado en curso) y `False` si el driver está cerrado o perdido.

### Edición de filas (`apply_changes`, `edits.py`, P5)
`apply_changes(change_set) -> int` aplica un `ChangeSet` (contrato v6) en UNA transacción, todo o nada, y devuelve cuántos cambios aplicó.

- Consultas parametrizadas (`%s`): `UPDATE t SET c = %s WHERE k = %s`, `INSERT INTO t (c) VALUES (%s)`, `DELETE FROM t WHERE k = %s`. Los valores (`None`, `bool`, `int`, `float`, `str`, `bytes`) solo viajan como parámetros; los identificadores salen de `quote_mysql`/`quote_pg` con `%` duplicado (`%%`), porque PyMySQL y psycopg interpretan `%` en el texto. En PostgreSQL `database` es el esquema.
- Cada cambio debe afectar EXACTAMENTE 1 fila; si no, rollback y `EditError` (subclase de `QueryError`) con `index` (desde 0) y la clave recortada a 80 caracteres. Un error del servidor en un cambio sale igual, como `EditError` con su `code`/`sqlstate`. MySQL/MariaDB cuenta filas CAMBIADAS (un UPDATE al mismo valor da 0): con 0 se cuenta la fila con `SELECT COUNT(*)` dentro de la transacción y se acepta si es 1.
- `read_only` se rechaza en el driver (`StatementRejected`, defensa en profundidad) y una transacción abierta también (`DriverError`). Si la conexión cae al confirmar, `ConnectionLost` avisa que no se sabe si se aplicó.
- MongoDB: `updateOne` con `$set`, `insertOne`, `deleteOne` con filtro por clave; antes de actualizar o borrar se cuentan los documentos de la clave (debe ser 1). Un `_id` de 24 hex se busca como `ObjectId` o como texto (`$in`), porque el grid muestra los `ObjectId` como texto. Un solo cambio es atómico por sí mismo; varios exigen transacción (conjunto de réplicas) y, sin ella, fallan sin aplicar nada (`QueryError`). Se rechazan nombres de campo que empiezan con `$` o contienen `.` y enteros fuera de 64 bits con signo (`StatementRejected`).
- `render_changes(engine, change_set, *, max_len=None) -> tuple[str, ...]`: el mismo armado, con los valores como literales escapados (MySQL con `escape_string`, PostgreSQL con `psycopg.sql.Literal`, mongosh con `quote_mongo`/`BinData`). SOLO para mostrar y para el historial (`max_len=PREVIEW_VALUE_LEN`, 80, añade `…`); nunca se ejecuta.

### Filtro por selección (`render_filter`, `filters.py`, P7)
`render_filter(engine, column, values, *, column_type="") -> str` arma la condición (SQL sin `WHERE`, o documento mongosh) que **sí se ejecuta**; por eso no usa los literales de `render_changes`, que dependen de la configuración del servidor. Tipos admitidos y rechazos en `services/session/README.md`; lanza `StatementRejected`. `is_mongo_document(texto)` dice si el texto es exactamente un documento para el intérprete que lo ejecutará.

| Valor | MySQL/MariaDB | PostgreSQL |
|---|---|---|
| texto imprimible sin `\` | `'o''k'` | `'o''k'` |
| texto con `\` o caracteres de control | `_utf8mb4 X'615c62'` | `E'a\\b'` |
| binario | `X'00ff'` | `E'\\x00ff'::bytea` |
| entero, flotante, decimal | `1`, `1.5`, `1000` | `1`, `'1.5'`, `'1000'` (toma el tipo de la columna) |
| fecha y hora | `'2024-01-02 03:04:05'` | igual, con `+00:00` si trae zona |

Identificadores con `quote_mysql`/`quote_pg` (sin duplicar `%`: no hay parámetros).

PostgreSQL, columnas `json`/`jsonb`: se compara `col::jsonb`. Un `JsonText` se usa tal cual (volver a codificarlo como JSON no hallaría ninguna fila); cualquier otro valor se escribe con `json.dumps`. Un `JsonText` fuera de una columna `json`/`jsonb` (también sin `column_type`) y un `ArrayText` en cualquier columna se rechazan.

## MongoDB (`MongoDriver`, `mongo_driver.py`)

`open_driver(conn, ...)` con `conn.engine == mongodb` devuelve un `MongoDriver` (misma interfaz y mismos errores). `execute` interpreta `Statement.text` (mongosh ya clasificado) con un intérprete propio y estricto (`mongo_script.py`): texto a `Plan`, sin `eval` ni JavaScript. Si no lo entiende, lanza `StatementRejected` (subclase de `QueryError`, como el rechazo de multi-sentencia) y no toca el servidor.

### Subconjunto aceptado
- Una sola sentencia (`;` final y comentarios `//` `/* */` permitidos; dos sentencias se rechazan, igual que `SELECT 1; SELECT 2` en SQL). Empieza con `db`, `show dbs|databases|collections|tables` o `use <base>`.
- Colección: `db.col`, `db.getCollection("a-b")`, `db["x.y"]`, `db.getSiblingDB("otra").col`.
- Lectura: `find`/`findOne` (encadenable: `sort limit skip projection hint maxTimeMS collation allowDiskUse batchSize toArray pretty count size itcount explain`), `aggregate` (colección y base), `count`, `countDocuments`, `estimatedDocumentCount`, `distinct`, `getIndexes`, `stats`, `db.getCollectionNames/getCollectionInfos/getName/stats/version/hello`.
- Escritura: `insertOne/Many`, `updateOne/Many`, `replaceOne`, `deleteOne/Many`, `findOneAndUpdate/Replace/Delete`, `drop`, `createIndex(es)`, `dropIndex(es)`, `renameCollection`, `db.createCollection`, `db.dropDatabase`, `aggregate` con `$out`/`$merge`. `deleteMany()` sin filtro se rechaza (hay que pasar `{}`); `update*` exige operadores o pipeline.
- `db.runCommand` / `db.adminCommand`: lista cerrada de comandos de lectura (`ping hello buildInfo listCollections listIndexes listDatabases dbStats collStats count distinct find aggregate explain serverStatus ...`) y de escritura (`insert update delete findAndModify create drop dropDatabase createIndexes dropIndexes renameCollection collMod`). Cualquier otro comando (`shutdown`, `createUser`, `killOp`, ...) se rechaza siempre.
- Valores: objetos y listas estilo JS (claves sin comillas, comillas simples, coma final), `ObjectId`, `ISODate`, `new Date`, `NumberLong/Int/Decimal`, `Decimal128`, `UUID`, `Timestamp`, `MinKey/MaxKey`, `BinData`, `/re/flags`, `Infinity`, `NaN`, `undefined` (= null).
- JavaScript del servidor: `$where`, `$function`, `$accumulator` (en cualquier clave de cualquier argumento), `eval` y `mapReduce` se rechazan. Funciones, flechas, plantillas, variables y aritmética también.
- `read_only` (defensa en profundidad): el driver clasifica con SU propio análisis (nunca con `Statement.kind`) y rechaza toda escritura antes de enviarla, incluidos `aggregate` con `$out`/`$merge` (también anidados) y comandos de escritura por `runCommand`. El límite real es un usuario de solo lectura en el servidor.
- `explain`: `db.col.find(...).explain("executionStats")`, `db.col.explain().find(...)`, `aggregate(...).explain()`, `count`, `distinct`. Se envía como comando `explain` (con `verbosity`) y cuenta como lectura.

### Conexión y errores
- `MongoClient(host, port, username, password, authSource="admin", directConnection=True)`: usuario y clave van como argumentos, nunca en una URI. Sin clave no se autentica. Timeouts de selección y conexión = `connect_timeout`; sin timeout de lectura (se cancela con `cancel()`). `retryReads/retryWrites` desactivados (la caída del túnel se informa de inmediato), `tz_aware`, `uuidRepresentation="standard"`, `DATETIME_AUTO`. Se hace un `ping` autenticado en la fábrica: la contraseña incorrecta falla al conectar, no en la primera consulta.
- Sin TLS (el túnel ssh es el canal; `Connection` no tiene campo de TLS ni de `authSource`). Limitación: el usuario debe estar definido en la base `admin`.
- Autenticación (código 18) = `ConnectError(code=18, sqlstate="28000")`, que `session` ya reconoce como `AuthRejected`. Caída de red (`AutoReconnect`, `NetworkTimeout`, `ServerSelectionTimeoutError`, `OSError`, código 91/11600) = `ConnectionLost` y el driver queda inutilizable. 11601/237 = `QueryCancelled`. El resto = `QueryError(code=...)` con el `errmsg` del servidor (en `BulkWriteError`, el del primer error de escritura). La contraseña se reemplaza por `***`.
- `close()` no espera más de 1 s al cierre de pymongo (`endSessions` bloquea sin red).

### Resultados
- Columnas: `_id` primero y luego las claves de primer nivel en orden de aparición en la PRIMERA página (`fetch_size` documentos). Claves que solo aparecen en páginas siguientes no se muestran. Tipo = nombre BSON (`objectId`, `string`, `int`, `long`, `double`, `bool`, `date`, `object`, `array`, `decimal`, `binData`...; mezcla = `int|string`).
- Celdas: escalares estables (`ObjectId` y `Decimal128` a `str`, fechas ISO con zona UTC, `Int64` a `int`, binario `0x...`); documentos y listas como JSON texto; clave ausente = `None`.
- Búsquedas vacías devuelven la columna `_id` sin filas (no "sin resultado"). `use` devuelve `columns == ()`.
- Escrituras devuelven una fila resumen (`acknowledged, insertedId` / `matchedCount, modifiedCount, upsertedId` / `deletedCount` ...) y `rowcount` con filas afectadas (insertadas; modificadas + upserted; borradas). `findOneAnd*` devuelve el documento.
- Paginación: pymongo con `batch_size = fetch_size`; la primera página se lee al abrir (para fijar las columnas), memoria acotada a una página más una fila. `has_more` exacto.
- Colecciones heterogéneas (solo `mongodb`): las claves que aparecen después de la primera página se añaden al final de `QueryResult.columns` en las páginas siguientes (las anteriores conservan orden y posición; las columnas solo crecen). Cada `fetch()` devuelve filas alineadas a SUS columnas, así que una página puede traer más columnas que la primera y que `Cursor.columns` al abrir. Una clave de la fila espiada (lookahead) no ensancha la página en curso. MySQL, MariaDB y PostgreSQL siguen con columnas constantes (`RawResult.grows` ausente, sin coste). Quien consume por páginas debe leer `page.columns` de cada página; `export_pages` ya lo hace.
- Sin transacciones: `begin/commit/rollback` lanzan `DriverError` y `in_transaction` es `False`. El modo "rollback al fallar" de `session` no puede usarse con MongoDB (no se finge un rollback). `params` no se admite.

### Cancelación
Cada operación lleva un `comment` único (`tdb-<uuid>`; un `.comment()` del usuario se ignora). `cancel()` busca la operación con `$currentOp` (`command.comment` o `cursor.originatingCommand.comment`) y la mata con `killOp`, reintentando hasta 1.5 s mientras la operación siga en curso (carrera con el arranque en el servidor). La operación bloqueada lanza `QueryCancelled` y la conexión queda reutilizable. Requiere privilegio `inprog` y `killop` (usuario root o rol `clusterMonitor`+`hostManager`); sin él, `CancelFailed`. Cerrar un cursor a medias hace `killCursors` (pymongo).

### Metadatos y snapshot
- `database` = nombre de la base (`None` = la actual; sin base, `test`). `list_databases` usa `listDatabases(authorizedDatabases=True)`; `list_tables` lista colecciones (sin vistas ni `system.*`) y `list_views` las vistas; `describe` infiere los campos con una muestra de 100 documentos ordenados por `_id` (determinista, `maxTimeMS` 10 s); inexistente = `QueryError`.
- `schema_snapshot`: una consulta por colección más `index_information()` (no es un número constante de consultas, a diferencia de SQL). Columnas = campos de la muestra (`_id` primero, luego orden alfabético para que el diff sea estable), `nullable` si falta o es nulo en algún documento de la muestra; `primary_key = ("_id",)`; índices no `_id_`; sin claves foráneas ni vistas. Los campos que solo aparecen fuera de los 100 primeros documentos no salen.
- `use_database(name)` valida el nombre (sin `. / \ " $ *` etc.; `InvalidDatabaseName`) y solo cambia la base por defecto de las siguientes sentencias (MongoDB crea las bases al escribir).

### Pruebas y evals de MongoDB
- Puerta (sin red, pymongo falso en `tests/driver_mongo_fakes.py`): `test_driver_mongo_script.py` (aceptados, rechazados, valores, bombas de anidamiento), `test_driver_mongo.py` (ejecución, paginación, `read_only` en 25 escrituras, errores, cancelación con `killOp`), `test_driver_mongo_client.py` (kwargs del cliente, sin URI, contraseña fuera de logs), `test_driver_mongo_rows.py`, `test_driver_mongo_heterogeneous.py` (eval de claves tardías dentro de la puerta y sabotaje que reintroduce la pérdida).
- Eval determinístico: `uv run python services/driver/evals/run_mongo_evals.py` (990 casos con semilla fija: sentencias aceptadas con ruido, JS inyectado, multi-sentencia, `read_only`, fuzz de 400 mutaciones que nunca produce un plan con JS, paginación). Umbral 100 %. Sabotajes verificados: quitar el escaneo de JS o el rechazo de `read_only` hace fallar puerta y eval.
- Eval heterogéneo: `uv run python services/driver/evals/run_heterogeneous_evals.py` (2100 comprobaciones, semilla fija: colecciones generadas con claves distintas por documento, `fetch_size` aleatorio, driver falso + `export_pages`; NDJSON y JSON deben devolver exactamente cada clave y valor, CSV exporta todo o falla cerrado sin archivo). Umbral 100 %. Sabotaje: anular `_MongoRaw._widen` lo hace fallar.
- Eval real con Docker (`evals/integration/test_driver_mongo_eval.py`, servicio `mongodb` de `scripts/evals/docker-compose.yml`, `mongo:latest` con auth, puerto `127.0.0.1:${TDB_EVAL_MONGO_PORT:-27117}`): conexión y listados, `find` paginado de 100 000 documentos (RSS +5 MB, umbral 40), cancelación de un `aggregate` con `$lookup` correlacionado (la operación desaparece de `$currentOp` y la conexión sirve), `read_only` con 9 escrituras bloqueadas y datos intactos, escrituras reales, JS y multi-sentencia rechazados, contraseña incorrecta (auth, sin filtrarla) y caída/reconexión con un reenviador TCP cortable.

## TLS y `auth_source` (contrato v6, `tls.py`)

El driver aplica `Connection.tls` en los 3 motores. Cada `_connect_kwargs` lleva un `TlsSpec` (y `auth_source`) (modo, rutas, host real, si hay túnel), así que también lo reciben la conexión de `KILL QUERY` de MySQL y el reconectar de `use_database` de PostgreSQL. **Falla cerrado**: tras conectar, si el modo no es `disabled`, el driver comprueba que la conexión quedó cifrada (`ssl.SSLSocket` en PyMySQL, `pgconn.ssl_in_use` en libpq, contexto TLS del cliente pymongo); si no, la cierra y lanza `ConnectError`. `tls_info()` devuelve el cifrado real: `TLSv1.3, verify_full` con TLS pedido; con `disabled`, `cifrado (oportunista, TLSv1.3)` si el servidor cifró igual o `sin cifrar` si de verdad no lo está (`None` solo si no se pudo comprobar). `probe_version()` consulta la versión de verdad (`SELECT VERSION()`, `SHOW server_version`, `buildInfo`).

| Modo | MySQL / MariaDB (PyMySQL, `ssl=SSLContext`) | PostgreSQL (libpq) | MongoDB (pymongo) |
|---|---|---|---|
| `required` | `CERT_NONE`, sin nombre | `sslmode=require` | `tls=True`, `tlsAllowInvalidCertificates=True` |
| `verify_ca` | `CERT_REQUIRED`, CA de `ca_file`, sin nombre | `verify-ca` + `sslrootcert` | `tlsCAFile`, `tlsAllowInvalidHostnames=True` |
| `verify_full` | `CERT_REQUIRED` + `check_hostname` | `verify-full` + `sslrootcert` | `tlsCAFile` (nombre verificado) |
| cert. cliente | `load_cert_chain(cert, key)` | `sslcert`, `sslkey` | `tlsCertificateKeyFile` (un solo PEM) |

- **No se usan los `ssl_*` sueltos de PyMySQL**: sin CA ni certificado `required` caería al modo PREFERRED de PyMySQL (texto plano si el servidor no ofrece TLS). Siempre se pasa un `SSLContext` (obliga TLS). Como PyMySQL, se quita `VERIFY_X509_STRICT` (los certificados autogenerados de MySQL no lo pasan); mínimo TLS 1.2.
- **Con túnel, el nombre verificado es el host real** (no `127.0.0.1`). MySQL: el contexto fija `server_hostname` al host real. PostgreSQL: `host=<real>` + `hostaddr=<extremo del túnel>` (el extremo debe ser una IP literal, si no falla). **MongoDB no puede**: pymongo verifica contra el host al que conecta y no permite otro nombre, así que `verify_full` con túnel lanza `ConnectError` sin conectar (usa `verify_ca`, que verifica la cadena y no el nombre).
- **MongoDB: certificado y llave de cliente en un mismo PEM** (pymongo solo acepta `tlsCertificateKeyFile`). Si `client_cert_file != client_key_file` falla cerrado; no se concatenan llaves en archivos temporales.
- `disabled` significa «no exigir TLS», no «forzar texto plano»: no se agrega ningún parámetro TLS, así que un servidor que cifra (PyMySQL PREFERRED, libpq `prefer`) conecta cifrado y `tls_info()` lo dice. Un servidor que exige TLS corta a MongoDB: el error dice «el servidor cerró la conexión: lo más probable es que exija TLS; usa required, verify_ca o verify_full». Detalle: PostgreSQL conserva el `sslmode=prefer` de libpq y PyMySQL su modo PREFERRED (comportamiento previo).
- **Errores** (`tls.explain`): `SSLCertVerificationError.verify_code` y patrones de texto de libpq/pymongo se traducen a mensajes fijos: "el certificado del servidor venció", "CA desconocida...", "el nombre del servidor no coincide con el certificado (host)", "el servidor no ofrece TLS", "no se pudo leer un archivo de certificado o llave", "la llave privada del cliente no se pudo leer", "el servidor rechazó el certificado de cliente..." (alertas `unknown ca`/`bad certificate`/`certificate required` que envía el servidor, distintas de la verificación del certificado del servidor; también el «connection closed» de MongoDB con certificado de cliente). Nunca citan el texto original; `_scrub` también sustituye las rutas configuradas por `<ca_file>`, `<client_cert_file>` y `<client_key_file>`.
- `auth_source` (solo MongoDB) llega como `authSource` (por defecto `admin`). Con otro motor, o sin contraseña, lanza `ConnectError` sin conectar.
- Pruebas: `tls_support.py` parchea PyMySQL, libpq y pymongo reales (sin red) y compara lo recibido con el modo; `test_driver_tls.py` cubre las 96 combinaciones motor x modo x túnel x certificado y los errores; `test_driver_tls_handshake.py` hace handshakes TLS reales en memoria (socketpair y PKI efímera: verify_full con túnel pasa por el nombre real, sin fijarlo falla por nombre, vencido, CA ajena, required); `test_driver_tls_evals.py` agrega la propiedad aleatoria de mensajes sin secretos (semilla fija, más de 900 casos) y 7 sabotajes (ignorar el modo, quitar `sslmode`/`hostaddr`, `tls` ausente o permisivo en Mongo, ignorar la especificación, no comprobar el cifrado) que deben romper el eval. **Sin verificar con servidores reales**: certificados de prueba en Docker pendientes.

## Errores

| Error | Cuándo |
|---|---|
| `DriverError` | base de todos |
| `ConnectError` | no se pudo conectar (`code`/`sqlstate`) |
| `QueryError` | error del servidor, con `code` (MySQL) o `sqlstate` (PostgreSQL) y su mensaje |
| `InvalidDatabaseName` | nombre de base inválido en `use_database` (es `QueryError` y `ValueError`) |
| `EditError` | un cambio de `apply_changes` falló o no afectó 1 fila (`index`, es `QueryError`) |
| `QueryCancelled` | MySQL 1317, PostgreSQL `57014` |
| `ConnectionLost` | caída a mitad de operación (túnel, red, `server has gone away`, `57P01`, `OSError`). El driver queda inutilizable: toda llamada posterior lanza `ConnectionLost`; hay que abrir otro |
| `DriverClosed` | uso tras `close()` |
| `CursorClosed` | `fetch` de un cursor cerrado |
| `CancelFailed` | falló el envío de la cancelación |

Ningún error ni log incluye la contraseña ni el DSN: los mensajes llevan `host:puerto` y el texto del servidor, y cualquier aparición de la contraseña se reemplaza por `***`. No se registra el texto de las sentencias (solo tipo y longitud). Errores que no vienen de la BD (bugs) se propagan sin traducir.

## Concurrencia
Una conexión no es multihilo: las operaciones se serializan con un bloqueo y `cancel()` es la única llamada que entra mientras otra bloquea.

## Pruebas y evals

- Puerta (sin red, DB-API falsos, < 2 s): `uv run pytest services/driver -q`. Fakes en `tests/driver_fakes.py`.
- Eval determinístico: `uv run python services/driver/evals/run_evals.py`. 200 casos de paginación con semilla fija (concatenación == filas originales, nunca más de `fetch_size` por petición, `has_more` exacto, `cursor` coherente) y 100 nombres hostiles (comillas, backticks, `;`, unicode) escapados en MySQL y PostgreSQL y 240 casos de `schema_snapshot` (MySQL, MariaDB, PostgreSQL con filas sintéticas barajadas, duplicadas y con vistas: el snapshot es exactamente lo esperado, orden estable, sin nombres repetidos, <= 6 consultas, ida y vuelta con el contrato). Umbral 100 %. Cada corrida agrega una línea a `evals/results.jsonl` (ignorado por git).
- Snapshot de esquema (`tests/test_driver_schema_{mysql,pg,common}.py`, `tests/driver_schema_rows.py`, `evals/integration/test_driver_schema_eval.py`): mapeo por motor, conteo de consultas con 1 y 500 tablas, nombres hostiles vinculados, errores, cancelación y `read_only`. Sabotajes verificados (puerta y eval fallan): perder el orden de las columnas del índice, incluir vistas, una consulta por tabla, nombre en el texto SQL. El eval real (Docker) afirma el snapshot exacto por motor.
- Base activa (`tests/test_driver_use_database.py`, `evals/run_database_evals.py`): 360 casos con semilla fija (120 por motor, nombres hostiles y fallos simulados): solo `DriverError`, `current_database()` cambia solo si tuvo éxito, el nombre nunca aparece en SQL, la conexión sigue usable, PostgreSQL conserva kwargs y `read_only` y no filtra la contraseña. Sabotajes ejecutables en la puerta (hacen fallar el eval): `USE` concatenado en MySQL y cerrar la conexión PostgreSQL antes de abrir la nueva. Umbral 100 %.
- Cierre sin leer (`tests/test_driver_close_drain.py`, `evals/integration/test_driver_unread_eval.py`): 0 fábricas nuevas para resultados pequeños, 1 `KILL` para uno enorme (3 millones de filas), idempotencia y reutilización de la conexión; sabotaje (KILL inmediato) hace fallar ambos.
- Seguridad (`tests/test_driver_safety.py`, `evals/integration/test_driver_safety_eval.py`): multi-sentencia rechazada con la tabla intacta (`SELECT 1; SELECT 2`, `UPDATE ..; DROP ..`, dentro de transacción, `params` vacíos), `;` dentro de cadena y comentario que sí ejecuta, `read_only` que falla un `INSERT`/`UPDATE`/DDL en el servidor y permite `SELECT`, y `read_only` que sobrevive a `use_database`. Sabotajes verificados: quitar el pipeline o no limpiar el bit `MULTI_STATEMENTS` hace fallar puerta y eval.
- Edición de filas (`tests/test_driver_edits.py`, `test_driver_edit_evals.py`, `evals/run_edit_evals.py`): update/insert/delete, 0 o 2 filas con rollback, `read_only`, transacción abierta, Mongo con y sin réplica, nombres hostiles (`a%s`, `100%`, backticks, `$ne`) con una propiedad de semilla fija y un eval de 300 casos (MySQL y PostgreSQL) cuyo SQL mostrado se re-parsea con sqlglot a UNA sentencia con los mismos identificadores y literales. Sabotajes ejecutables: quitar el `%%` de los identificadores y no escapar los literales hacen fallar las pruebas. **Sin verificar con servidores reales**: el conteo de filas de MySQL/MariaDB (`rowcount` cambiadas vs. coincidentes), tipos de PostgreSQL al vincular (`int` en columna `text`) y las transacciones de MongoDB en un conjunto de réplicas.
- Pruebas reales con Docker (MySQL, MariaDB, PostgreSQL: cancelación en el servidor y cancelación obsoleta, caída del túnel, millones de filas con memoria acotada, script de 5000 sentencias con 50 ms de latencia y cota de viajes por sentencia) viven en `services/driver/evals/integration/` (otro agente).
