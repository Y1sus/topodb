<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Servicio config: lectura, validación y guardado de connections.toml, policies.toml y keymap.toml. -->
# config

Paquete `tdb_config` (`src/tdb_config/`). Cubre `connections.toml`, `policies.toml` y `keymap.toml` (solo lectura). Solo depende de `tdb_contracts` y `tomli-w`.

## Ubicación

`config_dir(env, home)`: `$TDB_CONFIG_DIR`, luego `$XDG_CONFIG_HOME/tdb` (solo si es ruta absoluta), luego `~/.config/tdb`. Variables vacías se ignoran. El archivo es `connections.toml`. Se crea el directorio con 0700 y el archivo con 0600.

## Formato de `connections.toml`

```toml
schema_version = 7            # opcional, se asume 1 (v1 a v6 se migran al leer)

[[environments]]              # contrato Environment
name = "production"
color = "#ff0000"
policy = "strict"

[[connections]]               # contrato Connection
id = "prod-my"
name = "Prod MySQL"
folder = "Production/Clientes"   # carpetas anidadas con "/"
engine = "mysql"
host = "10.0.0.5"
port = 3306
user = "app"
database = "ventas"              # opcional (v2), no se inventa al migrar
environment = "production"       # debe existir en [[environments]]
secret_ref = "tdb/prod-my"       # la contraseña vive en el keyring, nunca aquí

[connections.tunnel]
kind = "ssh"

[connections.tunnel.ssh]
host = "bastion.example.com"
port = 2222
```

Motor `mongodb` (desde v5): mismos campos que los demás, sin campo `uri` (las URIs llevan contraseñas; `uri` falla como clave desconocida). El puerto es obligatorio, el contrato no aplica puertos por defecto (27017 es el habitual). `database` es la base de autenticación o por defecto y es opcional.

Campos de v6 (todos opcionales; un archivo v5 carga sin cambios): `[connections.tls]` (`mode` = `disabled` | `required` | `verify_ca` | `verify_full`, más `ca_file`, `client_cert_file` y `client_key_file`, solo rutas), `auth_source` (solo con `engine = "mongodb"`) y `user` + `secret_ref` en `[connections.tunnel.proxy]` (SOCKS5 con autenticación, la contraseña vive en el llavero). `tls` con `mode = "disabled"` no se escribe al guardar. Reglas completas en `contracts/README.md`.

```toml
[[connections]]
id = "dev-mongo"
name = "Dev Mongo"
engine = "mongodb"
host = "localhost"
port = 27017
user = "root"
database = "admin"
environment = "develop"
secret_ref = "tdb/dev-mongo"

[connections.tunnel]
kind = "none"                    # ssh y proxy igual que en los otros motores
```

`environments.policy` nombra una política de `policies.toml` (se verifica con `load_dir` o `check_references`, no en `load`).

Reglas cruzadas: ids de conexión únicos, nombres de ambiente únicos, cada `connection.environment` existe. Claves `password`, `passwd`, `pwd`, `passphrase` se rechazan en cualquier nivel. Archivo inexistente equivale a configuración vacía.

## Formato de `policies.toml`

```toml
schema_version = 6            # opcional, se asume la versión vigente

[policies.strict]             # el nombre sale de la clave de la tabla (slug)
read_only = true
delete_without_where = "block"
ddl = "confirm_typing_name"   # claves de regla = valores de Risk; acciones = valores de Action
```

Solo se aceptan `read_only` y las claves de `Risk` (`RULE_KEYS`). Una clave de regla desconocida (typo como `delete_whitout_where`), una acción desconocida, un campo `name` o `schema_version` dentro de la tabla, un nombre que no sea slug, una tabla que no es tabla o una versión futura (o anterior a 3) fallan con `ConfigError` en la línea exacta. Nada se ignora en silencio. Las reglas se guardan en el orden de `Risk`, las políticas en el orden del diccionario.

## Formato de `keymap.toml`

```toml
schema_version = 6            # opcional, se asume la vigente; una mayor falla

[keys]                        # acción = lista de teclas (o un texto suelto)
execute = ["ctrl+enter", "F5"]
quit = "ctrl+q"
```

Archivo inexistente equivale a `{}` (la tui usa sus atajos por defecto). Las teclas se normalizan (minúsculas, sin espacios en los extremos) y deben cumplir `^[a-z0-9_]+(\+[a-z0-9_]+)*$`. Fallan con `ConfigError` en la línea de la acción: acción desconocida (el mensaje lista las válidas), lista vacía, tecla vacía o con sintaxis inválida (`ctrl+`, `ctrl++f5`, `ctrl + f5`), tecla repetida en la misma acción, la misma tecla en dos acciones (el error cae en la segunda y nombra ambas), valor que no es lista ni texto, clave desconocida en la raíz, `keys` que no es tabla y versión futura. `config` valida solo la sintaxis; los nombres de tecla se comprueban contra Textual en la tui.

## API

| Función | Uso |
|---|---|
| `load_keymap(path, valid_actions) -> dict[str, tuple[str, ...]]` / `loads_keymap(text, valid_actions)` | Lee `keymap.toml`. Inexistente -> `{}` |
| `keymap_path(config_dir)` | `config_dir/keymap.toml` |
| `load(path) -> Config` / `loads(text)` | Lee y valida. Inexistente -> `Config()` vacío |
| `save(path, config)` | Atómico (temporal + `os.replace`), 0600, orden estable, idempotente |
| `dumps(config) -> str` | Serializa sin tocar disco |
| `migrate(data, migrations=None, current=SCHEMA_VERSION)` | Migraciones por versión (`MIGRATIONS[v]` lleva v -> v+1; hoy `1 -> 2 -> 3 -> 4 -> 5 -> 6 -> 7`) |
| `load_policies(path) -> dict[str, Policy]` / `loads_policies(text)` | Lee `policies.toml`. Inexistente -> `{}` |
| `save_policies(path, policies)` / `dumps_policies(policies)` | Atómico, 0600, valida clave == nombre y reglas sin duplicar |
| `check_references(config, policies)` | `ConfigError` si un `Environment.policy` no existe (ruta `environments[i].policy`) |
| `load_dir(dir) -> (Config, dict[str, Policy])` | Carga ambos archivos y verifica referencias; el error lleva la línea de `policy` en `connections.toml` |
| `add_connection`, `update_connection`, `remove_connection` | Puras: devuelven un `Config` nuevo |
| `folder_tree(connections) -> FolderNode` | Árbol anidado, carpetas y conexiones ordenadas sin distinguir mayúsculas |
| `update(path, change) -> Config` / `update_policies(path, change)` | Leer-modificar-escribir bajo lock: `change` recibe lo que hay en disco y devuelve el nuevo valor |
| `save(path, config, backup=False)`, `update(path, change, backup=False, expected=None)`, `save_policies(..., backup=False)`, `update_policies(..., backup=False, expected=None)` | `backup=True` hace la copia `.bak` antes de la primera escritura del proceso (ver Gestor de conexiones) |
| `backup_once(path) -> Path \| None` | Copia 0600 `<archivo>.bak`; si existe, `.bak.1`, `.bak.2`... Una vez por proceso y archivo; `None` si ya se hizo o no existe |
| `fingerprint(path) -> str` | SHA-256 del contenido (archivo inexistente = contenido vacío) |
| `ConfigChanged` | Subclase de `ConfigError`: `expected` no coincide con el disco, no se escribe |
| `slugify_id(name, existing_ids)` | Id válido para `Connection.id` y `secret_ref`: minúsculas, guiones, sin acentos, único (`-2`, `-3`...) |
| `duplicate_connection(config, id, new_name)` | Copia tras la original con id nuevo y sin `secret_ref` |
| `move_connection(config, id, folder)`, `rename_folder(config, old, new)` | Normalizan la carpeta; `rename_folder` incluye subcarpetas y falla si `old` no existe |
| `add_environment`, `update_environment`, `remove_environment(config, name)` | Valida color con el contrato; no borra un ambiente con conexiones |
| `clean_tls(connection)` | Con `tls.mode == disabled` quita `ca_file`, `client_cert_file` y `client_key_file` |
| `policy_templates() -> dict[str, Policy]`, `apply_policy_template(policies, name, template)` | Plantillas `open`, `strict`, `read_only`; `template` es el nombre o una `Policy` |
| `config_lock(dir, timeout=5.0)` | Context manager del bloqueo (ver Concurrencia) |
| `config_dir(env, home)`, `connections_path(dir)`, `policies_path(dir)` | Rutas |
| `locate(text, path) -> int \| None` | Línea de un campo (`connections[3].tunnel.ssh.port`) |

`Config(environments, connections)` es inmutable. 
## Concurrencia

`save`, `save_policies`, `update` y `update_policies` toman un bloqueo advisory `fcntl.flock` sobre `<config_dir>/.tdb.lock` (0600, el directorio queda 0700; Linux y Mac, sin dependencias). El archivo `.tdb.lock` es permanente a propósito: no se borra para evitar carreras. El lock es uno por directorio, así que `connections.toml` y `policies.toml` comparten exclusión.

- Reentrante en el mismo hilo; hilos y procesos distintos se excluyen entre sí.
- Espera acotada de 5 s (`DEFAULT_TIMEOUT`, sondeo cada 10 ms). Si no se obtiene: `ConfigError` `.tdb.lock: otra instancia de tdb está escribiendo la configuración (esperé 5 s)`. Se libera siempre, también ante excepción o muerte del proceso (lo suelta el kernel).
- Usa `update`/`update_policies` para cualquier leer-modificar-escribir: `save` solo protege la escritura atómica (tmp + `os.replace`), no una lectura previa. Las lecturas (`load`) no bloquean: el reemplazo atómico garantiza que nunca ven un archivo a medias.
- El importer (`services/importer/src/tdb_importer/apply.py`) envuelve su ciclo completo (leer, `.bak`, guardar) en `config_lock`; sus respaldos usan su propio `.bak` y no `backup_once`.

## Gestor de conexiones (P6)

- **.bak:** con `backup=True`, la primera escritura de cada proceso copia el archivo vigente a `<archivo>.bak` (0600, bajo el lock, y solo si la configuración nueva es válida). Si ya hay una `.bak` de otra sesión se usa `.bak.1`, `.bak.2`... y nunca se sobrescribe. Escrituras siguientes del mismo proceso no copian.
- **Cambio externo:** la tui guarda `fingerprint(path)` al leer y lo pasa como `expected` a `update`/`update_policies`. Si el contenido cambió (otro proceso o edición a mano) lanza `ConfigChanged` antes de llamar a `change`, sin escribir.
- **Plantillas:** `strict` bloquea `delete_without_where`, `update_without_where`, `drop` y `truncate`, `ddl` = `confirm_typing_name`, `write` = `confirm`. `read_only` activa `read_only` y bloquea toda escritura. `open` no define reglas. Los ambientes admiten los colores del contrato (hex `#rrggbb` o nombre en minúsculas).
- Pruebas: `test_config_edit.py` y `test_config_backup.py` (incluye cambio externo con dos procesos); eval: caso `edicion_bak_y_cambio_externo`.

## Versiones

- `save()` y `save_policies()` escriben v7 (`SCHEMA_VERSION` del contrato): `schema_version = 7` solo en el encabezado, sin estampa por entrada.
- `load()` lee v1 a v7. Cadena `1 -> 2 -> 3 -> 4 -> 5 -> 6 -> 7` en `migrate.py`: cada paso sube la versión del archivo y la de las entradas que ya la traen (`_restamp`), sin inventar campos ni estampas. `1 -> 2` no inventa `database`; `2 -> 3`, `3 -> 4` y `4 -> 5` no tocan datos (las políticas viven en `policies.toml`; v4 agrega contratos de historial y esquema; v5 agrega `Engine.MONGODB`, `_v4_to_v5` solo re-estampa; v6 agrega `tls`, `auth_source` y credenciales de proxy, todos opcionales: `_v5_to_v6` solo re-estampa y un archivo v5 carga con TLS desactivado; v7 agrega `StatementReport.warnings`, que no toca `connections.toml`: `_v6_to_v7` solo re-estampa). Idempotente y sin mutar la entrada.
- Una entrada con `schema_version` distinta de la del archivo falla con `ConfigError` en la línea de esa clave (`connections[1].schema_version`). Archivo con versión mayor a 6: `ConfigError` (`más nueva que la soportada`).
- `policies.toml` y `keymap.toml` nacieron en v3: sin versión se asume la vigente; de 3 a la vigente se aceptan sin migración; una mayor falla. En `policies.toml`, menor a 3 falla (`sin migración`).
- Fixtures legacy en `evals/valid/legacy_v1_*.toml`, `legacy_v2_*.toml`, `legacy_v3_*.toml`, `legacy_v4_*.toml` y `legacy_v5_*.toml` y `legacy_v6_*.toml` (con estampa por entrada, solo encabezado, sin versión, vacío). Pruebas en `test_config_migrate_v3.py`, `test_config_migrate_v4.py`, `test_config_migrate_v5.py` y `test_config_migrate_v6.py` (v5 -> v6, TLS, `auth_source`, proxy con credenciales) y `test_config_migrate_v7.py` (v6 -> v7, versión futura 8).

## Errores

`ConfigError(file, line, path, message)`. `str()`: `connections.toml:12: connections[3].port: fuera de rango (1..65535)`.

- Sintaxis TOML inválida: línea de `tomllib`, sin ruta.
- Errores de contrato y reglas cruzadas: `locate` busca la tabla `[[connections]]` n-ésima y la clave. Mejor esfuerzo: si la clave no existe devuelve el prefijo más largo que sí existe y, como último recurso, la tabla. Tablas inline y claves con puntos apuntan a la clave padre.
- `save` también falla con `ConfigError` ante errores de E/S o configuración inválida, sin dejar archivos temporales ni tocar el original.

## Pruebas y eval

- Puerta: `uv run pytest services/config -q` (incluye el eval determinístico, sin red, <2 s por prueba; bloqueo con hilos y procesos en `test_config_lock.py`). Migraciones v2 -> v3 a v5 -> v6 en `test_config_migrate_v3.py` a `test_config_migrate_v6.py`, políticas en `test_config_policies*.py`.
- Eval: `uv run python services/config/evals/run_evals.py`. Corpus: `evals/valid` y `evals/invalid` (connections.toml), `evals/valid_policies` y `evals/invalid_policies` (policies.toml), `evals/invalid_refs/<caso>/` (directorio con ambos archivos). Cada inválido declara `# expect_line:` y `# expect_path:` (y a veces `# expect_msg:`); los válidos de keymap declaran `# expect:` con la tabla en JSON. Keymap: `evals/valid_keymaps` (4) y `evals/invalid_keymaps` (22), 100 keymaps aleatorios válidos que dan la tabla esperada y 30 mutaciones rechazadas con la línea correcta. Además: 100 configuraciones aleatorias y 60 conjuntos de políticas (semilla fija) con ida y vuelta exacta, 60 mutaciones de connections.toml, 30 de policies.toml (typo de regla, acción desconocida, clave extra, versión futura, nombre inválido, `read_only` no booleano) y 10 referencias colgantes aleatorias, todas rechazadas con línea y ruta correctas. Concurrencia: 12 corridas aleatorias (semilla fija) con 2 a 4 hilos y 1 a 3 procesos mezclando altas de conexiones y políticas (sin pérdidas, sin temporales, todo 0600) más un caso de timeout y liberación ante excepción. Las configuraciones aleatorias incluyen `tls`, `auth_source` y proxy con credenciales, y hay mutaciones de `tls.mode`, `tls.ca_file`, `secret_ref` de proxy y `auth_source` con motor SQL. Todo archivo válido (v1 a v7) debe reescribirse en v7 sin estampas; la versión futura 8 se rechaza en connections, policies y keymap. Umbral 100 %. Sabotajes v6 verificados (cada uno hace caer puerta y eval): quitar `_v5_to_v6` de `MIGRATIONS` (111 pruebas y 39 casos del eval caen), y las reglas de `contracts` listadas en su README. Cada corrida agrega una línea a `evals/results.jsonl` (ignorado por git).
