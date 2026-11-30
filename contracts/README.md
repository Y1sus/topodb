<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
# Contratos

Esquemas compartidos entre servicios. Paquete `tdb_contracts` (dataclasses frozen, sin dependencias). Versión actual: `SCHEMA_VERSION = 7` (v2 añade `Connection.database`; v3 añade `Risk`, `Action`, `Policy`, `Decision`, `ScriptDecision`, `StatementReport` y amplía `Statement`; v4 añade `HistoryEntry` y los contratos de esquema; v5 añade `Engine.MONGODB`, sin campo `uri`; v6 añade `Connection.tls`, `Connection.auth_source`, credenciales de proxy SOCKS5 y el contrato de edición de filas `RowChange`/`ChangeSet`; v7 añade `StatementReport.warnings`).

| Contrato | Archivo | Uso |
|---|---|---|
| `Connection`, `Tunnel`, `SshTunnel`, `ProxySpec`, `Tls`, `TlsMode`, `SecretRef` | `connection.py` | config, tunnel, driver, importer |
| `Environment` | `environment.py` | config, guard |
| `Statement`, `StatementKind` | `statement.py` | driver (mínimo), sqlparse y guard en Fase 2 |
| `QueryResult`, `Column` | `result.py` | driver, tui |
| `RowChange`, `ChangeSet`, `EditKind`, `Value` | `edits.py` | tui (grid editable), session, driver |
| `ServerText`, `JsonText`, `ArrayText` | `server_text.py` | driver, export, tui |

| `Risk`, `Action` (orden `allow < confirm < confirm_typing_name < block`), `Policy`, `Decision`, `ScriptDecision` | `risk.py`, `policy.py`, `decision.py` | sqlparse (riesgos), guard, config (`policies.toml`), tui |
| `StatementReport` | `report.py` | driver, tui, history |

`Statement` lleva rango (`start`, `end`) en el script, `tables` y `risks`. Las claves de regla de `Policy` son los valores de `Risk` y una clave desconocida es error (un typo no apaga una regla).

## Reglas

- `from_dict(data, path)` valida y falla cerrado con `ContractError(path, message)`; `path` es el campo exacto (`connections[3].tunnel.ssh.port`).
- Campos desconocidos se rechazan. Claves `password`, `passwd`, `pwd` y `passphrase` se rechazan en cualquier nivel: los secretos viajan solo como `secret_ref` (`tdb/<id>`).
- `host`, `jump`, `user` e `identity_file` del túnel no pueden empezar con `-` (evita inyección de opciones en `ssh`).
- `host` (conexión, `tunnel.ssh` y `tunnel.proxy`) es un nombre (`[A-Za-z0-9_][A-Za-z0-9_.-]*`), IPv4 o IPv6 literal validado con `ipaddress`. Se guarda sin corchetes (`[::1]` se normaliza a `::1`). Sin zona (`%eth0`, que permitiría `::1%-oProxyCommand=x`), sin espacios, saltos ni metacaracteres. `:` y corchetes ya no se aceptan en nombres (`a]:[`, `1:2`, `db:3306` se rechazan). Aflojar esta validación no cambia la forma: `SCHEMA_VERSION` no cambia.
- `jump` es una lista separada por comas de `[usuario@]host[:puerto]`; el IPv6 va entre corchetes (`deploy@[2001:db8::2]:2200`). `parse_jump(spec)` y `SshTunnel.jump_hops` devuelven `JumpHop(host, port, user)`; saltos vacíos, puertos fuera de 1-65535 o IPv6 sin corchetes se rechazan en `tunnel.ssh.jump`.
- `Connection.tls` (v6): `Tls(mode, ca_file, client_cert_file, client_key_file)`. `mode` es `disabled` (por defecto, no se serializa), `required` (cifra sin verificar), `verify_ca` o `verify_full`. Solo rutas, nunca contenido ni contraseñas (una clave `password`/`passphrase` falla). Reglas: `verify_*` exige `ca_file`; `ca_file` solo con `verify_*` (con `required` daría falsa sensación de verificación); `client_cert_file` y `client_key_file` van juntos; con `disabled` no se admite ninguna ruta. Cada ruta: hasta 4096 caracteres, sin caracteres de control (NUL, saltos, ESC) y sin `-` inicial (un PEM pegado como ruta se rechaza).
- `Connection.auth_source` (v6): base de autenticación de MongoDB (`[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}` o `$external`). Con otro motor falla con `solo válido con engine=mongodb`.
- `ProxySpec.user` y `ProxySpec.secret_ref` (v6): SOCKS5 con autenticación. Van juntos o ninguno; la contraseña vive en el llavero bajo `secret_ref` y nunca en el TOML.
- `StatementReport.warnings` (v7): tupla de advertencias del servidor, opcional (`()` no se serializa). Máximo `MAX_WARNINGS = 20` textos de 1 a `MAX_WARNING_LEN = 200` caracteres, sin saltos ni caracteres de control; `from_dict` rechaza cualquier violación con la ruta `warnings[i]`. `clean_warnings(items)` normaliza sin lanzar (descarta no texto y vacíos, cambia controles por espacio, recorta con `…`, tope 20) y lo usan driver y session. Las filas afectadas NO tienen campo nuevo: se reutiliza `rows_affected` (`None` si el motor no da conteo). No se agregó a `HistoryEntry`.
- `ChangeSet(table, database, changes)` y `RowChange(kind, key, values)` (v6, `edits.py`): `kind` es `update`, `insert` o `delete`. `update` y `delete` exigen `key` (la clave primaria o única, sin NULL); `update` e `insert` exigen `values`; `insert` no admite `key` y `delete` no admite `values`. Un `ChangeSet` lleva de 1 a 5000 cambios. Nombres de tabla, base y columna: no vacíos, hasta 128 caracteres, sin caracteres de control; hasta 1024 columnas por mapa. `Value` = `None | bool | int | float | str | bytes`: enteros de 64 bits, `NaN` e infinitos rechazados, `str` y `bytes` de hasta 1 MiB (el texto debe ser UTF-8 válido). En `to_dict` los `bytes` van como `{"$b64": "<base64>"}` y la ida y vuelta conserva el tipo exacto. Una columna llamada `password` es válida (las claves prohibidas aplican solo a la estructura, no a los nombres de columna). Los constructores validan igual que `from_dict`, copian los mapas y los dataclasses son hashables; tratar los mapas como inmutables. `ChangeSet` no se persiste, por eso no lleva `schema_version`.
- `schema_version` es opcional en la entrada; si aparece, debe ser el actual.
- `ServerText` (`server_text.py`): un `str` con el texto exacto del servidor y `nested()` para la forma estructurada, leída solo cuando se pide. En PostgreSQL, `json` y `jsonb` llegan como `JsonText` y los arreglos como `ArrayText`; MySQL y MongoDB no los usan. Quien necesite saber si un valor es compuesto usa `isinstance`, nunca el nombre del tipo. `Value` no admite subclases: para editar o insertar se pasa `str(valor)`. No cambia la forma serializada (sigue siendo texto), así que `SCHEMA_VERSION` no sube.

## Cambiar un contrato

1. Incrementa `SCHEMA_VERSION` en `version.py`.
2. Crea `tests/schema_v<N>.json` con `describe()` de `tdb_contracts.schema`. No edites el snapshot anterior: la prueba `test_contracts_schema.py` falla si la forma cambia sin versión nueva.
3. Actualiza los servicios que lo consumen en el mismo cambio.

## Pruebas y evals

- Puerta: `uv run pytest contracts/tests` (incluye el eval determinístico).
- Eval: `uv run python contracts/evals/run_evals.py`. Corpus TOML en `evals/valid` y `evals/invalid`, más mutación de cada campo, campos desconocidos y claves de contraseña inyectadas. Umbral 100 %. Además, el eval genera 200 `ChangeSet` aleatorios de semilla fija (todos los tipos de `Value`, nombres de columna hostiles) con ida y vuelta exacta por JSON y comparando tipos, y 300 mutaciones que deben fallar con la ruta exacta (tabla, `changes`, `kind`, claves, NaN, enteros, texto y binario excesivo, base64 inválido, límite de columnas). Fixtures de v7 en `evals/report_valid` y `evals/report_invalid` (advertencias con salto, vacías, de 201 caracteres, no texto, más de 20, no lista). Fixtures de v6 en `evals/valid` (TLS, `auth_source`, proxy con credenciales) y `evals/invalid` (rutas hostiles, modos y reglas cruzadas). Cada corrida agrega una línea a `evals/results.jsonl` (ignorado por git).
- Sabotajes v6 verificados (se introdujo el defecto, cayeron la puerta y el eval, se revirtió): aceptar `auth_source` con cualquier motor; permitir `verify_*` sin `ca_file`; permitir cert sin key; aceptar `-` inicial en rutas; proxy con `user` sin `secret_ref`; aceptar `NaN`; `delete` con `values`; clave con NULL; tope de 5000 cambios en el constructor.
