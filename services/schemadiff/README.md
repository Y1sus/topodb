<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Servicio schemadiff: compara dos instantáneas de esquema y produce un informe. -->
# schemadiff

Compara dos `SchemaSnapshot` (contrato v4, `contracts/src/tdb_contracts/dbschema.py`), por ejemplo Develop contra Production, y devuelve un `SchemaDiff`. Solo lectura: nunca genera ni ejecuta DDL. Solo stdlib.

## API (`tdb_schemadiff`)

```python
diff_snapshots(left, right, *, left_label="izquierda", right_label="derecha",
               ignore_tables=(), ignore_extra=False) -> SchemaDiff
render_text(diff, *, max_changes=None) -> str   # informe en español agrupado por tabla
summarize(diff) -> dict[str, int]               # conteo por ChangeKind (siempre las 12 claves)
is_rename(change) -> bool                       # INDEX_CHANGED / FOREIGN_KEY_CHANGED que es un renombre
class SchemaDiffError(ValueError)
```

`SchemaDiffError`: motores distintos (incluye MySQL vs MariaDB) y nombres repetidos dentro de un mismo nivel (tablas, columnas, índices, FKs).

## Reglas

- Mismo `engine` en ambos lados. El nombre de `database` se ignora.
- Independiente del orden de tablas, columnas, índices y FKs. Salida ordenada por (tabla, kind en el orden de `ChangeKind`, nombre).
- Tablas, columnas, índices y FKs se emparejan por nombre exacto (sensible a mayúsculas; en MySQL la sensibilidad real depende del servidor, aquí siempre es exacta).
- `diff(a, a)` no tiene cambios; `diff(b, a)` es el espejo de `diff(a, b)` (kinds ONLY_LEFT/RIGHT y left/right intercambiados).
- Columnas: `COLUMN_ONLY_*` con `left`/`right` = descripción completa (`int NOT NULL DEFAULT 0 auto_increment`). `COLUMN_CHANGED` con `left`/`right` describiendo solo lo que difiere (`int NOT NULL` vs `bigint NULL`, `DEFAULT 1` vs `sin default`, `auto_increment` vs `sin extra`). No detecta renombres de columna (aparece como solo-izquierda + solo-derecha).
- Clave primaria: `PRIMARY_KEY_CHANGED`, el orden de columnas importa. `left`/`right` = `(a, b)` o `(ninguna)`.
- Índices: por nombre. `INDEX_CHANGED` si difieren columnas (orden relevante) o unicidad, con `left`/`right` = `(a, b) UNIQUE`. Si un índice solo-izquierda y otro solo-derecha tienen mismas columnas y unicidad (distinto nombre), se reporta un único `INDEX_CHANGED` con `name` = nombre izquierdo y `left`/`right` = los dos nombres (renombre). Con varios candidatos iguales se emparejan en orden alfabético de nombre. Si el introspector también lista la PK como índice, la diferencia aparecerá dos veces (PK e índice).
- FKs: por nombre. `FOREIGN_KEY_CHANGED` si difieren columnas, tabla o columnas referenciadas, ON DELETE u ON UPDATE (`left`/`right` = `(a) -> t(id) ON DELETE CASCADE ON UPDATE NO ACTION`). Mismo emparejamiento de renombres que en índices.
- `is_rename` distingue renombre de cambio de definición porque toda descripción de definición empieza con `(`; un nombre de índice o FK que empiece con `(` se confundiría.

## Normalización (exacta)

Tipos (`normalize_type`), se aplican en ambos lados antes de comparar:
1. Fuera de literales entre comillas simples: minúsculas, espacios colapsados, sin espacios junto a `(`, `)` y `,` (`decimal(10, 2)` = `DECIMAL(10,2)`). Los literales (`enum('A','b')`) conservan mayúsculas: `'A'` y `'a'` difieren.
2. MySQL y MariaDB: se quita el ancho de visualización de `tinyint|smallint|mediumint|int|integer|bigint(N)` (`int(11)` = `int`, `int(10) unsigned` = `int unsigned`), salvo `tinyint(1)` que se conserva. `integer` = `int`. `bool`/`boolean` no se tocan (en MySQL son distintos de `tinyint`).
3. PostgreSQL: `int`/`int4`/`integer` = `integer`, `int2`/`smallint`, `int8`/`bigint`, `bool`/`boolean`, también con sufijo `[]`. El ancho `int(11)` NO se quita en PostgreSQL.

Default (`normalize_default`): `None` (sin default) siempre difiere de cualquier valor, incluido `NULL` y `''`.
1. Se recorta el espacio exterior.
2. Un literal entre comillas simples o dobles pasa a comillas simples (`"abc"` = `'abc'`); el contenido se compara tal cual (mayúsculas relevantes).
3. Sin comillas: si es una de `null, true, false, current_timestamp, current_date, current_time, localtime, localtimestamp, now, uuid, curdate, curtime` (con `()` vacío opcional) se pasa a minúsculas y se quita el `()` vacío (`CURRENT_TIMESTAMP` = `current_timestamp()`). Con precisión se conserva (`current_timestamp(6)` difiere de `current_timestamp`).
4. Cualquier otra cosa se compara con espacios colapsados. `'0'` y `0` NO se igualan, ni `'abc'` y `abc`, ni `0` y `0.0`, ni `'NULL'` y `NULL`.

Extra (`normalize_extra`): minúsculas y espacios colapsados. `ignore_extra=True` lo omite por completo (comparación y descripciones).

Acciones de FK (`normalize_action`): mayúsculas y espacios colapsados; `None` = `NO ACTION` en todos los motores. Solo en MySQL y MariaDB `RESTRICT` = `NO ACTION`. En PostgreSQL son distintos.

Nulabilidad: nunca se normaliza.

## Límites

No compara vistas, triggers, procedimientos, permisos, charset/collation, motor de tabla, particiones, comentarios, orden físico de columnas ni expresiones de default específicas de PostgreSQL (`'x'::text`, `nextval(...)`). No valida referencias entre tablas (una FK a una tabla ausente no es error). `ignore_tables` aplica por nombre exacto a ambos lados.

## Pruebas y evals

- Puerta: `uv run pytest services/schemadiff -q -n 8` (~1 s).
- Eval: `uv run python services/schemadiff/evals/run_evals.py` (umbral 100%). Genera 340 snapshots aleatorios por mutación (17 tipos x k=1..3) más 85 mixtos, con semilla fija y variantes de superficie (`int(11)`, `INT`, `bool`...). Exige exactamente las diferencias inyectadas (kinds, tablas, nombres y textos), identidad con orden barajado (850 pares), simetría, invariancia al orden, orden de salida, `ignore_extra`, `ignore_tables` e idempotencia de la normalización. `main()` mide además 2000 tablas x 30 columnas (tope 2 s) y agrega una línea a `evals/results.jsonl`.
