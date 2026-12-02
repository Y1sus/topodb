<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Historial y auditoría de ejecuciones de tdb en SQLite con búsqueda de texto completo. -->
# history

Historial y auditoría de ejecuciones en SQLite local. Paquete `tdb_history`. Solo stdlib (`sqlite3` con FTS5). Usa el contrato `HistoryEntry` (v4) de `contracts/`; no lo modifica.

## API

```python
from tdb_history import HistoryStore, HistoryError, default_path, redact_statement

default_path(env=None) -> Path          # $TDB_DATA_DIR/history.sqlite, o $XDG_DATA_HOME/tdb/..., o ~/.local/share/tdb/...

store = HistoryStore(path=None, *, retention_days=90, max_entries=100_000, clock=None)
store.record(entry) -> int              # redacta, inserta, devuelve el id; seguro entre hilos
store.search(query=None, *, connection_id, environment, outcome, kind, since, until, limit=100, offset=0)
store.get(entry_id) -> HistoryEntry | None
store.count(query=None, **mismos_filtros) -> int
store.prune() -> int                    # borra por días y por máximo; devuelve cuántas
store.clear() -> int
store.close()                           # idempotente; también context manager

redact_statement(text) -> (texto, redactado)
```

- `search` y `count` comparten el mismo constructor de `WHERE`. Orden: más reciente primero (`ts` real, desempate por `id` descendente).
- `since` y `until` son ISO-8601 UTC con `Z` (con o sin fracción), inclusivos. Un valor mal formado lanza `ValueError`. `limit` u `offset` negativos también.
- `retention_days=0` o `max_entries=0` desactivan ese límite. `clock` devuelve un `datetime` (naive se toma como UTC) y solo lo usan la retención y el nombre del respaldo de corrupción.
- Errores de archivo (ilegible, sin permisos, esquema futuro, cerrado) lanzan `HistoryError`. Los mensajes nunca incluyen texto de sentencias.
- `record` ignora `entry.id` (lo asigna SQLite), reemplaza NUL por U+FFFD y sustituye sustitutos Unicode sueltos, así que no falla por texto raro. `redacted` del resultado es `entry.redacted or hubo_redacción`.

## Esquema SQLite (`PRAGMA user_version = 1`)

- `entries`: `id` (autoincremento), `ts` (original), `ts_key` (`ts` normalizado a 6 decimales, sirve para ordenar y filtrar), `connection_id`, `environment`, `text`, `kind`, `outcome`, `action`, `risks` (JSON), `tables` (JSON), `confirmed`, `redacted`, `rows_affected`, `elapsed`, `error`.
- Índices: `(ts_key, id)`, `connection_id`, `environment`, `outcome`.
- `entries_fts`: FTS5 de contenido externo sobre `text`, `error` y `tables`, con `unicode61 remove_diacritics 2`, sincronizada con triggers de insert, update y delete.
- Modo WAL, `synchronous=NORMAL`, `secure_delete=ON`, `busy_timeout=5000`. Una conexión por hilo y un lock de escritura; cada escritura es `BEGIN IMMEDIATE`.
- Una versión de esquema mayor que la conocida lanza `HistoryError` y no toca el archivo.

## Búsqueda

`query` nunca llega crudo a `MATCH`. Se normaliza (NFKC), se extraen los términos alfanuméricos (`[^\W_]+`), y cada uno se pasa entre comillas: `"término"` o `"término"*` si el usuario escribió `*` pegado. Resultado:

- Sin distinguir mayúsculas ni acentos (`malaga` encuentra `Málaga`).
- Todos los términos deben aparecer (AND implícito), en `text`, `error` o `tables`.
- `NEAR`, `AND`, `OR`, `NOT`, `-`, `"`, paréntesis y `col:` son texto o separadores, nunca operadores. `a OR b` busca los tres términos `a`, `or`, `b`.
- Máximo 32 términos.
- `None`, vacía o solo espacios: sin filtro de texto. Con texto pero sin ningún término buscable (`"`, `*`, `---`): no devuelve nada.
- Una palabra sin `*` es palabra completa: `selec` no encuentra `select`, `selec*` sí.

## Redacción (falla cerrado)

Antes de guardar `text` y `error` se enmascaran con `'***'` los literales que siguen a credenciales, y `redacted` queda en `True`. No se guarda el valor original en ningún lado (ni tablas, ni índice FTS, ni WAL).

Cómo funciona (`src/tdb_history/redact.py`):

1. URLs `esquema://usuario:clave@host`: la clave pasa a `***` (se busca el último `@` dentro de los primeros 4096 caracteres sin espacios ni comillas).
2. Un lexer SQL propio separa cadenas (`'..'`, `".."`, `` `..` ``, `$$..$$`, `$tag$..$tag$`, `E'..'`), comentarios (`--`, `#`, `/* */`, y `/*! */` `/*M! */` como código) y palabras.
3. Se arma una ventana de 40 caracteres (sin contar espacios ni comentarios) tras cualquier palabra que contenga `password`, `passwd`, `passphrase`, `pwd`, `secret`, `token`, `api_key`, `apikey`, `credential`, `private_key`, `access_key`, `bearer`, `crypt` o `identified`. Todo literal que empiece dentro de la ventana se enmascara y reabre la ventana. Tras un `IDENTIFIED`, las palabras `BY`, `AS` y `USING` también la reabren, así que un plugin de nombre largo no la agota (cubre `IDENTIFIED BY`, `IDENTIFIED WITH x BY|AS`, `PASSWORD '..'`, `SET PASSWORD`, `WITH [ENCRYPTED] PASSWORD`, `CREATE SERVER/USER MAPPING ... password`, `MASTER_PASSWORD=`, `crypt()`, `AES_ENCRYPT`, etc.).
4. Un literal que contiene una palabra sensible seguida de un valor (`'host=h password=x'`, `'{"password":"x"}'`) se enmascara completo.
5. SQL dentro de un literal (`SET @s = '...'`, `PREPARE st FROM '...'`): si el contenido tiene una palabra sensible, se desescapa (con y sin escapes `\`; `$$..$$` va tal cual) y se redacta como una sentencia. Si ahí aparece una clave, se enmascara el literal entero y la clave se borra también del `error`. Se analizan 2 niveles de anidado; un literal con palabra sensible más adentro se enmascara sin analizar. La palabra sensible sola (`'identified'`) no tapa nada.
6. `'literal' = password` enmascara el literal. En `INSERT/REPLACE` con una columna sensible se enmascaran todos los literales siguientes hasta `;`.
7. El lexer se ejecuta en dos modos (MySQL con escapes `\`, y PostgreSQL sin ellos salvo `E'..'`) y se enmascara la unión. Cadenas o `$$` sin cerrar se enmascaran hasta el final.
8. En `error` y en comentarios también se enmascara el valor sin comillas de `password=x`, `pwd: x`. Además, los secretos hallados en `text` se borran del `error` (los servidores suelen repetir la sentencia; máximo 512 secretos distintos de 4 o más caracteres).

Límites conocidos (no hay forma de saberlo sin esquema):

- Un literal que no sigue a una palabra sensible, como una columna llamada `pw`, no se detecta.
- Una clave que llega por una variable aparte (`SET @p = 'x'` y luego `CONCAT('ALTER USER u IDENTIFIED BY ', QUOTE(@p))`) no se puede detectar por texto: `'x'` se guarda visible. Tampoco una sentencia armada por trozos o codificada (`CHAR()`, hex, base64).
- Con 3 o más niveles de anidado se tapa el literal, pero si el servidor repite en el `error` solo la clave, no se borra (salvo por las reglas de `password=valor` y URL).
- Una clave después de más de 40 caracteres de la palabra sensible, salvo en `INSERT`, no se detecta.
- Valores sin comillas tras una palabra sensible en SQL (no son sintaxis válida de contraseña) no se tocan fuera de comentarios y errores.
- Palabras sensibles disfrazadas con caracteres de ancho cero. El ancho completo sí se normaliza.
- Falsos positivos a propósito: `WHERE column_name = 'password'` seguido de otro literal cercano lo enmascara; `'password reset'` queda en `'***'`.
- Si el servidor devuelve un `error` con la clave sin repetirla de `text` (por ejemplo una clave que solo aparece en el error), solo se detecta por las reglas de `password=valor` y URL.

## Limpiar el historial ya guardado

Las reglas de redacción solo se aplican al registrar. Para las entradas anteriores:

```bash
uv run python -m tdb_history            # solo cuenta; abre en solo lectura y no modifica nada
uv run python -m tdb_history --apply    # redacta con las reglas actuales (cerrar tdb antes)
```

`--path ARCHIVO` apunta a otro historial. La salida lleva solo conteos, nunca sentencias. No usa `HistoryStore`: no poda, no crea archivos y no aparta los corruptos. `--apply` escribe con `secure_delete`, reconstruye el índice FTS y vacía el WAL; no deja copia, porque contendría las claves. Sale con 0 si terminó, 1 si otro proceso impidió vaciar el WAL (cerrar tdb y repetir) y 2 ante un error. No limpia `session.toml`, los `history.sqlite.corrupt-*` (los lista), respaldos ni instantáneas del disco, y no recupera una clave que solo aparezca en un `error` y ya no esté en su sentencia. Una clave real que estuvo guardada debe cambiarse en el servidor.

## Retención

`prune()` corre al abrir y cada 500 registros, y se puede llamar a mano. Primero borra entradas con `ts` anterior a `clock() - retention_days` (por tiempo real, no por texto); después, si quedan más de `max_entries`, borra las más antiguas (`ts_key`, `id`). `clear()` borra todo, vacía el índice y trunca el WAL.

## Privacidad

Se guarda: fecha, conexión, ambiente, texto de la sentencia (redactado), tipo, resultado, acción de la política, riesgos, tablas, confirmación, filas, tiempo y error (redactado). No se guardan contraseñas, resultados de consultas ni datos de conexión. El directorio se crea con 0700 y el archivo, `-wal` y `-shm` quedan en 0600 (un archivo existente se aprieta a 0600). Un directorio existente que pasó el llamador de forma explícita no se cambia; el directorio por defecto sí se aprieta a 0700.

## Corrupción

Si al abrir el archivo no es una base SQLite, falla `PRAGMA quick_check` o está corrupto, se mueve (con `-wal` y `-shm`) a `history.sqlite.corrupt-<fecha>[-n]` y se crea uno nuevo. Si no se puede mover, lanza `HistoryError`. Errores de permisos o `locked` no mueven nada. La corrupción que aparece después de abrir se reporta como `HistoryError` y se resuelve en la siguiente apertura.

## Cómo probar

```bash
uv run pytest services/history -q -n 8                     # puerta (sin red, < 2 s por prueba)
uv run pytest services/history -q -m timing -o addopts="--disable-socket"   # rendimiento reducido
uv run python services/history/evals/run_evals.py          # eval completo con rendimiento (~8 s)
uv run python services/history/evals/sabotage.py           # rompe 10 cosas y verifica que se detectan
```

Eval (`evals/run_evals.py`, umbral 100 %, resultados en `evals/results.jsonl`, ignorado por git):

- Oráculo en Python puro: 3000 entradas aleatorias, 300 combinaciones de filtros y consultas (incluye hostiles) con la misma lista y el mismo orden, 200 ida y vuelta.
- Corpus de 410 sentencias con canarios aleatorios (MySQL y PostgreSQL, SQL anidado en literales, error que repite solo la clave, comentarios, mayúsculas, espacios raros, eco en `error`): ninguno aparece en los bytes de `.sqlite`, `-wal`, `-shm` ni en ninguna tabla. Más 100 sentencias benignas que no deben cambiar.
- Limpieza: 205 sentencias guardadas con la clave en claro, tras `--apply` sin rastro en tabla, índice ni bytes.
- Ciclo de vida: registrar, podar, reabrir; conteo, contenido, FTS, integridad y permisos.
- Rendimiento (en `main()`): búsqueda FTS sobre 100 000 filas p95 < 50 ms y registro > 2000 filas/s por reloj. Referencia en esta máquina: p95 6.8 ms y 27 000 filas/s.
- Rendimiento reducido (`pytest -m timing`, 10 000 filas): mismos umbrales, pero el de registro se mide por CPU del hilo (`record_cpu_rps`). Hay unos 400 `fsync` por cada 10 000 registros, así que el reloj mide el disco: con 12 ms por `fsync` ya baja de 2000 filas/s. `test_modo_wal_y_version` fija los dos ajustes que deciden cuánto se sincroniza (`synchronous=NORMAL` y `wal_autocheckpoint` de 1000 páginas o más). Un checkpoint forzado en el código o las esperas por bloqueo no los ve la puerta: solo el umbral por reloj de `main()`, que se corre a mano.
