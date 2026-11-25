<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
# completion

Motor de autocompletado puro (SQL y MongoDB): sin UI, sin E/S, sin estado. Paquete `tdb_completion` (`src/tdb_completion/`). Depende solo de `tdb_contracts` (`Engine`) y de `sqlglot==30.33.0` (lista de palabras clave por dialecto). No importa `tdb_sqlparse`: el escáner léxico es propio y mínimo (mismas ideas: strings, comentarios, dollar quoting, backticks, `DELIMITER`).

## API

```python
from tdb_completion import Catalog, Completion, CompletionKind, MemoryCatalog, complete

complete(text: str, cursor: int, catalog: Catalog, engine: Engine, *, limit: int = 30) -> list[Completion]
```

- `Catalog` (Protocol, lo implementa la tui con una caché): `databases()`, `tables(database=None)`, `columns(table, database=None)` (`[]` si no está cargada). Aquí solo se consume; nunca se hace E/S.
- `CompletionKind`: `KEYWORD`, `DATABASE`, `TABLE`, `COLUMN`, `FUNCTION`.
- `Completion(label, insert, kind, detail="", replace_start=0)`: la tui reemplaza `text[replace_start:cursor]` por `insert`. `detail` es la tabla de una columna, `tabla de <base>`, `alias de <tabla>` o `CTE`.
- `MemoryCatalog({base: {tabla: [columnas]}}, default=...)`: catálogo en memoria para pruebas y evals.
- `mysql` y `mariadb` usan el dialecto MySQL; `postgresql` el de PostgreSQL; `mongodb` va por su propia ruta (sección MongoDB). Antes de la Fase 5b `mongodb` caía en la ruta MySQL y devolvía palabras clave SQL y backticks.

`complete` nunca lanza: texto no `str`, `limit <= 0` o `engine` inválido devuelven `[]`; el cursor se recorta a `[0, len(text)]`.

## Qué sentencia y dónde

1. Se escanea el texto y se corta por `;` (y por `DELIMITER xx` de MySQL). Solo cuenta la sentencia bajo el cursor.
2. Si el cursor está dentro de un string, comentario (`--`, `#` en MySQL, `/* */`, anidado en PG), dollar quoting (PG) o número: lista vacía. Un cursor dentro de una línea `DELIMITER` también da vacío.
3. Prefijo = identificador parcial a la izquierda del cursor. Con comilla abierta (`` ` `` en MySQL, `"` en PG) el prefijo es lo escrito tras la comilla y `replace_start` apunta a la comilla. Una comilla sin cerrar solo cubre hasta el fin de línea, así el resto de la sentencia sigue analizándose.

## Reglas de contexto

El estado de cláusula se calcula con una pila por paréntesis (subconsultas y funciones heredan o reinician la cláusula).

| Posición | Candidatos |
|---|---|
| tras `SELECT`, `WHERE`, `ON`, `USING` de join, `GROUP BY`, `ORDER BY`, `HAVING`, `SET` de `UPDATE` o `ON DUPLICATE KEY UPDATE`, `RETURNING` | columnas de las tablas del alcance, alias/tablas del alcance (tipo `TABLE`), funciones y palabras clave de operando (`NULL`, `NOT`, `CASE`, ...) |
| `INSERT INTO t (` | solo columnas de `t` |
| tras `FROM`, `JOIN`, `INTO`, `UPDATE`, `TABLE`, `DESCRIBE`, `DESC`, `TRUNCATE` | tablas, CTE y bases |
| `USE`, `DATABASE`, `SCHEMA`, `SHOW TABLES FROM` | bases |
| `algo.` | alias o tabla del alcance: sus columnas; base: sus tablas; tabla del catálogo fuera del alcance: sus columnas. `db.tabla.`: columnas. En posición de tabla, `algo` se resuelve solo como base |
| tras un operando completo (`FROM clientes |`, `ORDER BY id |`) | solo palabras clave que siguen a esa cláusula (`WHERE`, `LEFT JOIN`, `ASC`, ...) |
| inicio de sentencia, tras `UNION`, `EXPLAIN`, `WITH x AS (` | sentencias de inicio (`SELECT`, `INSERT INTO`, `UPDATE`, `DELETE FROM`, ...) y resto de palabras clave |
| tras `AS`, `LIMIT`, número | nada |

Alcance: las tablas de la **sentencia entera** (no solo las anteriores al cursor), con alias con o sin `AS`, `db.tabla`, listas con coma y joins. Subconsultas y CTE son mejor esfuerzo: las tablas de una subconsulta entran al mismo alcance y una tabla derivada o CTE no aporta columnas.

Palabras clave: las de `sqlglot.dialects.{mysql,postgres}.Tokenizer.KEYWORDS` (filtradas de ruido de otros motores) más extras con varias palabras (`GROUP BY`, `LEFT JOIN`, ...). Funciones: lista curada por dialecto.

## Quoting

`insert` lleva comillas (backticks MySQL/MariaDB, comillas dobles PostgreSQL, con duplicado del carácter interno) solo si el nombre lo exige: espacios o caracteres raros, empieza con dígito, palabra reservada del dialecto o, en PostgreSQL, tiene mayúsculas. Si el usuario ya abrió la comilla, siempre se quotea, y si la comilla de cierre ya está justo en el cursor no se repite. Con comilla abierta no se ofrecen palabras clave ni funciones.

## Ranking (determinístico)

Clave de orden: clase de coincidencia (0 igual, 1 prefijo, 2 subcadena, 3 subsecuencia; insensible a mayúsculas), tipo según contexto (columnas antes de tablas en `SELECT`, tablas antes de bases en `FROM`), prioridad de palabra clave dentro de la cláusula (extensión: sin ella `AS` y `BY` ganarían por longitud), longitud y orden alfabético. Sin sugerencias duplicadas por `(tipo, insert)`. El orden del catálogo no influye.

## MongoDB

`complete(..., Engine.MONGODB)` despacha en `_complete.py`, tras recortar la ventana, a `_mongo.complete_mongo`. La ruta SQL no cambia. El catálogo se lee igual (`databases()` no se usa; `tables(base)` son colecciones y `columns(coleccion, base)` los campos del `describe`), con la misma envoltura `_Safe` (excepciones, `None`, no-`str` y duplicados se ignoran; una consulta por llamada).

Escáner propio (`_lex`, iterativo, sin recursión): strings `'` `"` `` ` ``, comentarios `//` y `/* */`, regex, `;` y salto de línea a profundidad 0 como separadores (mismas reglas que mongoparse: una línea que sigue a `.`, `(`, `[` continúa). Cursor dentro de un string, comentario o regex, o paréntesis que no cuadran: lista vacía.

| Posición | Candidatos (`kind`, `detail`) |
|---|---|
| inicio de sentencia | `db`, `show` |
| `show ` | `dbs`, `collections`, `databases`, `tables` |
| `db.`, `db.getSiblingDB("x").` | colecciones de la base (`TABLE`, `colección`) y métodos de base (`FUNCTION`): `getCollection`, `getSiblingDB`, `runCommand`, `adminCommand`, `getCollectionNames`, `getCollectionInfos`, `stats`, `createCollection`, `dropDatabase` |
| `db.col.`, `db.getCollection("c").`, `db["c"].` | métodos de colección (26, ver `_mongo_words.COLL_METHODS`) |
| `db.col.explain().` | `find`, `aggregate`, `count`, `distinct` |
| `.find(...).` | modificadores de cursor: `sort limit skip projection project hint collation maxTimeMS batchSize comment allowDiskUse pretty toArray explain count size itcount` |
| `.aggregate(...).` | `toArray`, `pretty`, `explain` |
| `.explain().find(...).` | como `find` sin `explain count size itcount`; `.explain().aggregate(...).` solo `toArray`, `pretty` |
| tras `toArray count size itcount explain`, `findOne(...).` y cualquier otro método | nada |
| `find({`, `findOne`, `count*`, `distinct(f, {`, `update*/delete*/findOneAnd*` (filtro) | campos (`COLUMN`) y `$and $or $nor $expr $text $comment` |
| `{campo: {` | `$eq $gt $gte $lt $lte $ne $in $nin $exists $regex $options $not $type $size $all $elemMatch $mod $bits*`; `$elemMatch: {` sin campos |
| `$or/$and/$nor: [{` | como filtro; `$expr: {` y `$group`/`$project` anidados: operadores de agregación (`$eq $gt $and $cond $sum $concat ...`) |
| `aggregate([{` | etapas: `$match $group $project $sort $limit $skip $lookup $unwind $addFields $set $unset $count $facet $sample $sortByCount $replaceRoot $replaceWith $bucket $bucketAuto $unionWith $graphLookup` |
| `{$match: {` | como filtro; `{$project\|$addFields\|$set\|$sort: {` campos; `{$group: {` `_id`; `{$group: {x: {` acumuladores; `{$lookup: {` `from localField foreignField as let pipeline`; `pipeline: [{`/`$facet: {a: [{` etapas |
| `{ ... {` de proyección, `sort(`, `hint(`, `projection(`, `insertOne/Many`, `replaceOne`, `createIndex` | campos |
| `updateOne(f, {`, `$set: {` | `$set $unset $inc $push ...`; dentro de `$set: {` campos; `updateOne(f, [{` etapas |

Reglas:
- Solo se sugiere lo que aceptan a la vez el intérprete estricto del driver (`mongo_script.py`) y mongoparse sin `UNCLASSIFIED`. Por eso no salen `bulkWrite`, `remove`, `collMod`, `min`, `max`, `getName`, `version`, `hello`, `db.aggregate`, `explain().countDocuments`, ni nada de JavaScript (`forEach`, `map`, ...).
- Nunca se sugieren `$where`, `$function`, `$accumulator` (el driver los rechaza en cualquier clave) ni `$out`, `$merge` (escriben).
- Los operadores van sin comillas. Una clave que no es identificador (`e-mail`, espacios, comillas, saltos, `$x`) se inserta con comillas dobles y escapes JSON (`"e-mail"`); jamás con backticks. Se verifica contra el parser real: el `insert` reparsea al nombre exacto.
- Las colecciones se insertan tal cual (`db.users`, `db.audit.log` es la colección `audit.log`). Las que no son identificadores ASCII (`mi-coleccion`, con espacios o `$`) no se sugieren porque exigirían reemplazar el `.` anterior (`db["mi-coleccion"]`) y `replace_start` siempre apunta al inicio del prefijo.
- Detalle: los métodos son `FUNCTION`, operadores y palabras `KEYWORD`, colecciones `TABLE`, campos `COLUMN`. No hay `DATABASE` en MongoDB (las bases se sugieren solo vía `show` y `getSiblingDB("...")`, que lee `tables(base)`).
- Ranking: coincidencia (igual, prefijo, subcadena, subsecuencia), campos y colecciones antes que métodos y operadores, orden del catálogo o de popularidad, longitud y alfabético.

Límites conocidos: no se completa dentro de strings (`getCollection("us|")`, `"$campo"`); en valores (`{a: |`) y en argumentos de opciones no se sugiere nada; los campos son los de primer nivel del `describe` (no hay rutas anidadas ni los campos tras `$project`/`$group`); `use <base>` no se ofrece (mongoparse lo marca `UNCLASSIFIED`); las claves de comando de `runCommand` no se sugieren; los operadores de agregación y de campo son una lista curada, no la totalidad de MongoDB.

## Robustez y límites

- Catálogo que lanza, devuelve `None`, no-`str`, vacíos o duplicados: se ignora y sigue. Cada método se consulta una vez por llamada.
- Texto enorme: si `len(text) > 40 000` solo se mira una ventana de 20 000 caracteres a cada lado del cursor (alineada al salto de línea siguiente al inicio). Un string o comentario que empiece fuera de la ventana puede confundir el estado; los offsets de `replace_start` siempre son del texto original.
- Los `CREATE TABLE ... (` no sugieren columnas; `SHOW` y `SET` fuera de `UPDATE` solo dan palabras clave.
- Esquemas de PostgreSQL (`public.tabla`) no están modelados: el calificador debe ser una base del catálogo o una tabla/alias.
- Las palabras clave se insertan siempre en mayúsculas.
- `/*! ... */` de MySQL se trata como comentario.

## Estructura

| Archivo | Responsabilidad |
|---|---|
| `_types.py`, `catalog.py` | `Catalog`, `CompletionKind`, `Completion`, `MemoryCatalog` |
| `_scan.py` | Escáner léxico: tokens, separadores, `DELIMITER`, dollar quoting |
| `_analyze.py` | Cláusula en el cursor, alcance con alias, CTE, calificador |
| `_words.py` | Palabras clave (sqlglot), funciones, reservadas, listas por cláusula |
| `_quote.py` | Quoting por dialecto |
| `_complete.py` | Ventana, sentencia, candidatos, ranking y `complete` (despacha MongoDB) |
| `_mongo.py` | MongoDB: escáner, posición en la cadena `db.*`, roles de objeto, candidatos |
| `_mongo_words.py` | MongoDB: métodos, modificadores de cursor y operadores permitidos |

## Pruebas y evals

- Puerta: `uv run pytest services/completion -q -n 8` (~3 s). `test_completion_table.py` (más de 150 textos por dialecto), `test_completion_robust.py`, `test_completion_units.py` y `test_completion_evals.py` (corre el eval) y `test_completion_mongo.py` (MongoDB).
- Eval: `uv run python services/completion/evals/run_evals.py`. Cada corrida agrega una línea a `evals/results.jsonl` (ignorado por git) y sale 1 bajo umbral.
  - Corpus de 440 contextos en `evals/corpus/*.toml` (texto, cursor, motor, catálogo, lista esperada, modo `top1`/`ordered`/`top5`/`empty`). Inequívocos: 100 % en top-1. Ambiguos: al menos 95 % con el esperado en el top-5.
  - Propiedades con semilla fija sobre 2000 textos armados con fragmentos etiquetados (oráculo por construcción): nunca sugiere en strings/comentarios, nunca excepción, determinismo, sin duplicados, `replace_start` válido, `insert` es un solo token según el tokenizador de sqlglot. Más catálogos rotos y cursores fuera de rango.
  - Rendimiento (solo `main()`; también `pytest -m timing`): p95 < 30 ms con 500 tablas y más de 5000 columnas.
- MongoDB (`evals/mongo_evals.py`, corpus en `evals/corpus_mongo/`, se ejecuta dentro de `run_evals.py`; umbral 100 %, semilla propia `SEED + 2` para no tocar el flujo aleatorio de SQL):
  - Corpus de 192 contextos con expectativas escritas a mano (modos `top1`, `ordered`, `set`, `contains`, `absent`, `empty`); se regenera con `uv run python services/completion/evals/make_mongo_corpus.py` y una prueba verifica que los TOML coinciden.
  - Oráculo con el driver y mongoparse reales (solo en pruebas y evals; el paquete no los importa): para cada contexto de cadena, los métodos sugeridos son exactamente los que aceptan ambos (con señuelos como `bulkWrite`, `remove`, `min`, `forEach`); cada operador sugerido se ejecuta en una sentencia real; ninguna palabra sugerida está en `JS_KEYS`, `$out` o `$merge`; los `insert` de campos y colecciones reparsean al nombre exacto, incluso con nombres raros.
  - Propiedades con semilla fija sobre plantillas válidas y mutadas: sin excepción, determinismo, `limit` recorta, nada dentro de literales ni comentarios, sin duplicados, `replace_start` válido, sin backticks, `insert` de un solo token, coincidencia con el prefijo. Robustez: catálogos rotos y sucios, cursor fuera de rango, anidamiento de 100 000 llaves, una consulta al catálogo por llamada.
  - Rendimiento: p95 < 30 ms con 500 colecciones y 5000 campos (también en `pytest -m timing`).
  - Sabotaje (se corrió y falló, luego se revirtió): agregar `$where` a `FIELD_OPS` falla `operadores_aceptados:field_ops`, `sin_palabras_rechazadas`, `prop:sin_palabras_rechazadas` y un caso del corpus; agregar `bulkWrite` a `COLL_METHODS` falla `metodos_exactos:coll`, `coll_getCollection`, `sibling` y 2 casos; `$out` en `STAGES` falla `operadores_aceptados:stages`, `sin_palabras_rechazadas` y 2 casos; `countDocuments` en `EXPLAIN_TARGETS` falla `metodos_exactos:explain` y 2 casos; `min` en `CURSOR_AGGREGATE` falla `metodos_exactos:aggregate` y `explain_aggregate`.
- El corpus SQL se regenera con `uv run python services/completion/evals/make_corpus.py` (oráculo propio; reutiliza el vocabulario de `_words` para elegir prefijos únicos, pero nunca llama a `complete()`); una prueba verifica que los TOML coinciden con el generador.
