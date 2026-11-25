<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
# mongoparse

Separa scripts estilo mongosh en sentencias y clasifica cada una por riesgo. El `guard` decide la acción a partir de `Statement.kind` y `Statement.risks`. Paquete `tdb_mongoparse` (`src/tdb_mongoparse/`), sin dependencias externas. Habla con el resto solo vía `tdb_contracts` (`Statement`, `StatementKind`, `Risk`). No depende de `Engine.MONGODB`.

**El parser es propio y estricto. No evalúa JavaScript.** Solo reconoce un subconjunto: lo que cae fuera es `UNCLASSIFIED`. Principio rector: falla cerrado. `UNCLASSIFIED` siempre se **suma** a los riesgos conocidos, nunca los reemplaza.

## API

```python
from tdb_mongoparse import parse_script
parse_script(text: str) -> tuple[Statement, ...]
```

- Solo lanza `TypeError` si `text` no es `str`. Cualquier otra entrada (basura, NUL, 200 000 llaves anidadas, excepción interna, `RecursionError`) produce `UNCLASSIFIED`, nunca una excepción.
- **Invariantes:** `Statement.text == text[start:end]`, exacto (es lo que el driver envía). `start` salta el espacio inicial y `end` queda sin espacio final. Los rangos van en orden y no se solapan. Las sentencias vacías (solo `;`, espacios o comentarios) se omiten. Los comentarios iniciales y finales de una sentencia quedan dentro del texto.
- `risks` sale sin repetidos y en el orden de declaración de `Risk`. `DROP` implica `DDL` y `WRITE`; `DDL` implica `WRITE`.
- `tables` son nombres de **colección**, únicos y ordenados: `users` para `db.users`, `otra.users` si la base viene de `db.getSiblingDB("otra")`. `db.a.b` es la colección `a.b` (igual que mongosh). `renameCollection("x")`, `createCollection("x")`, `$out`/`$merge` y `runCommand({collStats: "x"})` aportan la colección destino. Con `UNCLASSIFIED` por error de sintaxis `tables` puede quedar vacío.

## Separación de sentencias

Una sentencia termina en `;` o en un salto de línea (`\n`, `\r`, U+2028, U+2029) a profundidad 0 de `() [] {}`. La sentencia continúa en la línea siguiente si la actual acaba en `.`, `,`, `(`, `[`, `{`, `:` o un operador, o si la siguiente empieza con `.`, `(` o `[` (como JavaScript, no hay inserción de `;` ahí). Respeta strings `'..'` y `".."` con escapes, plantillas con backtick, comentarios `//` y `/* */` y literales regex (`/;/`, `/["']/`). Un string sin cerrar termina en el salto de línea. Un comentario de bloque con salto de línea no corta: si eso fusiona dos sentencias, el resultado no parsea y sale `UNCLASSIFIED` con los riesgos de ambas.

## Subconjunto aceptado

Una sentencia es `show dbs|databases|collections|tables` o `db<cadena>`. La cadena son accesos `.nombre`, `["nombre"]` (solo string literal), llamadas `(args)`. Se permiten espacios, saltos y comentarios entre cualquier par de piezas (`db . x . deleteMany ( { } )`). Los nombres distinguen mayúsculas.

- Raíz: `db`, `db.getSiblingDB("x")` (encadenable), `db.getCollection("x")`, `db.x`, `db["x"]`. Un acceso sin llamada extiende el nombre de la colección (`db.a.b`). Un acceso con llamada es método.
- Valores (argumentos): objetos (claves sin comillas, con comillas simples o dobles, numéricas), arrays, strings con todos los escapes JS (`\n \xHH \uHHHH \u{H..}`; los octales se rechazan), números (`-5`, `+3`, `1e3`, `0x1F`, `.5`, `5.`), `true`, `false`, `null`, `undefined`, `NaN`, `Infinity`, regex `/../flags`, comas finales y las funciones de tipo `ObjectId`, `ISODate`, `Date`, `NumberLong`, `NumberInt`, `NumberDecimal`, `UUID`, `BinData`, `Timestamp`, `MinKey`, `MaxKey` (con o sin `new`, argumentos literales). Anidamiento máximo 64.
- Cursor tras `find`/`aggregate`: `sort limit skip projection project hint collation maxTimeMS batchSize comment allowDiskUse pretty min max` y terminales `toArray count size itcount explain` (nada puede seguir a un terminal).
- `db.<col>.explain(...)` solo admite `find`, `aggregate`, `count` o `distinct` a continuación.

**`UNCLASSIFIED`** para todo lo demás: `function`, `=>`, `for`, `while`, `if`, `var/let/const`, `eval`, `sleep`, `load`, `require`, `this`, `db.eval`, `mapReduce`, `use`, `show users|profile|...`, identificadores sueltos o variables, `Date.now()`, backticks, spread, claves computadas o abreviadas, `?.`, `[0]`, concatenación, BigInt, métodos fuera de la lista, `.forEach/.map/...` tras un terminal, claves `$where`, `$function`, `$accumulator` (en cualquier parte de los argumentos), clave `__proto__` (en JS fija el prototipo y el filtro llegaría vacío), `$and/$or/$nor` vacíos o con elementos que no son objetos (error del servidor), argumentos con tipo o cantidad incorrectos.

## Clasificación

### `kind` y riesgos por operación (colección)

| Operación | kind | Riesgos |
|---|---|---|
| `find` | `SELECT` | `SELECT_WITHOUT_WHERE_OR_LIMIT` si el filtro es vacío o siempre verdadero **y** no hay `limit(n)` con n entero finito distinto de 0 |
| `findOne`, `count`, `countDocuments`, `estimatedDocumentCount`, `distinct`, `getIndexes`, `stats`, `explain().find/aggregate/count/distinct` | `SELECT` | ninguno |
| `aggregate` sin `$out`/`$merge` | `SELECT` | ninguno |
| `aggregate` con `$out` o `$merge` en cualquier parte del pipeline (también dentro de `$facet`, `$unionWith`) | `OTHER` | `DDL`, `WRITE` |
| `insertOne`, `insertMany` | `INSERT` | `WRITE` |
| `updateOne`, `updateMany`, `replaceOne`, `findOneAndUpdate`, `findOneAndReplace` | `UPDATE` | `WRITE`; `UPDATE_WITHOUT_WHERE` si el filtro es vacío o siempre verdadero |
| `bulkWrite` | `UPDATE` | `WRITE`; por cada operación interna: `UPDATE_WITHOUT_WHERE` (update/replace) o `DELETE_WITHOUT_WHERE` (delete) con filtro vacío o siempre verdadero |
| `deleteOne`, `deleteMany`, `findOneAndDelete`, `remove` | `DELETE` | `WRITE`; `DELETE_WITHOUT_WHERE` si el filtro es vacío, siempre verdadero o falta |
| `drop`, `dropIndex`, `dropIndexes` | `DDL` | `DROP`, `DDL`, `WRITE` |
| `createIndex`, `createIndexes`, `collMod`, `convertToCapped` | `DDL` | `DDL`, `WRITE` |
| `renameCollection(x [, dropTarget])` | `DDL` | `DDL`, `WRITE`; además `DROP` si el segundo argumento no es `false` |

Se marca también `deleteOne`, `findOneAndDelete`, `findOneAndUpdate`, `findOneAndReplace` y `replaceOne` con filtro vacío (más estricto que el mínimo pedido): afectan un documento arbitrario.

### Nivel base de datos y comandos

| Sentencia | kind | Riesgos |
|---|---|---|
| `show dbs\|databases\|collections\|tables` | `SELECT` | ninguno |
| `db.getCollectionNames()`, `getCollectionInfos()`, `stats()` | `SELECT` | ninguno |
| `db.dropDatabase()` (también tras `getSiblingDB`) | `DDL` | `DROP`, `DDL`, `WRITE` |
| `db.createCollection(x)`, `db.createView(x, ...)` | `DDL` | `DDL`, `WRITE` |
| `db.runCommand(c)` / `db.adminCommand(c)` con primer comando en `ping listCollections listDatabases dbStats collStats count find aggregate` (`c` es objeto o string) | `SELECT` | `find`: igual que `find`; `aggregate` con `$out`/`$merge`: `OTHER` + `DDL` + `WRITE` |
| cualquier otro comando (`drop`, `delete`, `insert`, `update`, `createIndexes`, `serverStatus`, ...) | `OTHER` | `UNCLASSIFIED` + riesgos por palabra clave |

El comando es la **primera clave** del objeto. Un objeto con alguna clave numérica es `UNCLASSIFIED` (en JavaScript esas claves se ordenan primero).

### Filtro vacío o siempre verdadero

Para `find`, `update*`, `replaceOne`, `findOneAnd*`, `delete*`, `remove` y `bulkWrite` el filtro es "vacío o siempre verdadero" si es: ausente, `null`, `undefined`, `{}` (con espacios o comentarios dentro) o un objeto cuyas claves son todas verdaderas, donde una clave es verdadera si es:

- `$expr` con una constante verdadera: `true`, número distinto de 0 (NaN cuenta), string que no empieza con `$`, array, objeto literal sin claves `$`, o `{$literal: <verdadero>}`.
- `$and` con lista no vacía donde todos los elementos son siempre verdaderos.
- `$or` con al menos un elemento siempre verdadero.
- `$comment`.

`$expr: "$$ROOT"` (y cualquier variable `$$x` salvo `$$REMOVE`) cuenta como verdadero; `"$campo"` no.

**Operadores desconocidos fallan cerrado.** En posición de filtro (el objeto del filtro y cada elemento de `$and/$or/$nor`, recursivo) toda clave que empiece con `$` fuera de `$and $or $nor $expr $text $comment` hace `UNCLASSIFIED` (`{$alwaysTrue: 1}`, `{$jsonSchema: {}}`, `{$sampleRate: 1}`). Los operadores dentro de un campo (`{a: {$gt: 1}}`) no se revisan. Un `delete`/`update` así sale con `DELETE_WITHOUT_WHERE`/`UPDATE_WITHOUT_WHERE` por palabra clave.

Cualquier otro filtro (`{_id: {$exists: false}}`, `{$expr: {$eq: [1, 1]}}`, `{a: {$gte: MinKey}}`...) se considera legítimo aunque sea verdadero en la práctica.

### Fallo cerrado

Si algo no se puede clasificar: `UNCLASSIFIED` más los riesgos que ya se conocían más los **riesgos por palabra clave** (`implied_risks`) sobre el texto de la sentencia (minúsculas, con `\uXXXX`, `\xXX` y `\u{..}` decodificados): `delete|remove` suma `DELETE_WITHOUT_WHERE` y `WRITE`; `update|replace|bulkwrite|findandmodify|save` suma `UPDATE_WITHOUT_WHERE` y `WRITE`; `drop` suma `DROP`, `DDL`, `WRITE`; `create|rename|collmod|convertto|ensureindex|reindex|shard|$out|$merge` suma `DDL` y `WRITE`; `insert|mapreduce|compact|shutdown|setparameter|fsync|killop|eval|function|=>|require|load(` suma `WRITE`. Sobre-marca a propósito (`find({a: "deleted"}).forEach(...)` suma `DELETE_WITHOUT_WHERE`). Si el `kind` calculado era `SELECT` pasa a `OTHER`. Una escritura conocida mantiene su `kind` (`deleteMany({$where: "x"})` es `DELETE`). Si el clasificador lanza cualquier excepción o `RecursionError`, la sentencia sale `OTHER` + `UNCLASSIFIED` + riesgos por palabra clave.

## Contrato para el oráculo con servidor real

Lo que debe cumplir `parse_script` y se puede contrastar contra MongoDB real:

1. Toda sentencia que cambie datos o esquema en el servidor **debe** llevar `WRITE` (nunca `SELECT` sin riesgos), con o sin `UNCLASSIFIED`.
2. `DELETE_WITHOUT_WHERE` / `UPDATE_WITHOUT_WHERE`: la sentencia sin `UNCLASSIFIED` afecta (o puede afectar) a **todos** los documentos de la colección. Una sentencia sin ese riesgo y sin `UNCLASSIFIED` con filtro real no vacío debe dejar documentos sin tocar si existen documentos que no cumplen el filtro. Falsos negativos aceptados: los filtros verdaderos que el parser no entiende (ver límites).
3. `SELECT_WITHOUT_WHERE_OR_LIMIT`: `find` sin filtro efectivo ni `limit` devuelve toda la colección.
4. `DROP` + `DDL` + `WRITE`: tras ejecutarla desaparece una colección, un índice o la base. `DDL` + `WRITE`: cambia esquema sin perder datos.
5. Para cada sentencia sin `WRITE` (solo lecturas): el conteo de documentos y los índices de todas las colecciones no cambia tras ejecutarla.
6. Texto enviado al servidor: `Statement.text`, tal cual (se ejecuta con el intérprete JavaScript del cliente; este servicio no lo transforma).
7. `kind=OTHER` sin `UNCLASSIFIED` solo ocurre con `$out`/`$merge` (y lleva `DDL` + `WRITE`).

## Decisiones que el oráculo debe contrastar

- `use <base>` y `show users|profile|log` son `UNCLASSIFIED`.
- Con filtro vacío también se marcan `deleteOne`, `findOneAndDelete`, `replaceOne`, `findOneAndUpdate` y `findOneAndReplace`, no solo `deleteMany`/`updateMany`/`remove`.
- `UNCLASSIFIED` siempre añade los riesgos por palabra clave: los conjuntos de riesgos de sentencias `UNCLASSIFIED` están sobre-marcados a propósito y no son exactos.
- `tables` queda vacío cuando hay error de sintaxis.
- `find` y el comando `find` son las únicas lecturas que marcan `SELECT_WITHOUT_WHERE_OR_LIMIT`.

## Límites conocidos

- **Filtros indecidibles.** Solo se reconocen las formas listadas arriba. `{_id: {$exists: true}}`, `{$expr: {$eq: [1, 1]}}`, `{a: {$gte: MinKey()}}` o `{$nor: [{$expr: false}]}` cuentan como filtros legítimos.
- **Strings construidos.** `db["dele" + "teMany"]({})` no se parsea: sale `UNCLASSIFIED`, y los riesgos por palabra clave no ven el nombre partido (solo `UNCLASSIFIED` y, si aparece, otra palabra clave). La política debe tratar `UNCLASSIFIED` como bloqueo o confirmación fuerte.
- **`aggregate` sin `$match` ni `$limit`** no marca `SELECT_WITHOUT_WHERE_OR_LIMIT` (solo `find` y el comando `find`). `countDocuments({})` tampoco.
- **`kind` de un `$out` es `OTHER`**, no `DDL`, por contrato con la política.
- **`tables`** no incluye las colecciones de `$lookup`/`$unionWith` ni la base por defecto (no se conoce la base del `db` sin `getSiblingDB`).
- **Sentencias con error de sintaxis** pierden `tables`.
- **Identificadores con escapes Unicode** (`db.x.drop()`) o espacios Unicode no JS no se aceptan: salen `UNCLASSIFIED` (con la palabra clave decodificada, así que mantienen `DROP`).
- **`use <base>`** es `UNCLASSIFIED`; `show log|users|profile` también.
- **Comentarios HTML** (`<!--`, `-->`) y otras rarezas de JavaScript sloppy no se tratan como comentarios: la sentencia no parsea y sale `UNCLASSIFIED`.
- **`Date`**: solo `new Date("..")`, `Date()` sin aritmética.

## Estructura

| Archivo | Responsabilidad |
|---|---|
| `_scan.py` | Escáner léxico: cortes por `;`/salto, spans de strings, comentarios, plantillas y regex |
| `_values.py` | Parser estricto de valores y de la cadena `db.x.y(...)` (sin evaluar JavaScript) |
| `_classify.py` | `kind`, riesgos, tablas, filtros siempre verdaderos, riesgos por palabra clave |
| `_script.py` | `parse_script`: orquesta, arma los `Statement` y falla cerrado |

## Pruebas y evals

```bash
uv run ruff format services/mongoparse && uv run ruff check services/mongoparse
uv run pytest -q services/mongoparse -n auto          # puerta: ~230 pruebas, ~1.6 s, sin red
uv run python services/mongoparse/evals/run_evals.py  # eval completo con rendimiento
uv run python services/mongoparse/evals/run_evals.py --full  # 5x generación y mutaciones
```

- Puerta (`tests/test_mongoparse_*.py`): separación y rangos, clasificación por operación, filtros siempre verdaderos, JavaScript rechazado, evasiones (corchetes, escapes, comentarios, strings con `;`, mayúsculas, `getSiblingDB`, `this`), profundidad enorme, tamaño, mutaciones que nunca lanzan, el eval completo y el sabotaje.
- Eval (`evals/run_evals.py`), umbral 100 %:
  - Corpus etiquetado a mano en `evals/corpus/*.toml` (383 casos): sql, y por sentencia `kind`, riesgos exactos, colecciones y (opcional) texto exacto.
  - Metamórfico (`mongo_variants.py`): 32 bases (borrados y updates vacíos en todas sus formas, `$out`, drops, comandos) con 60 variantes cada una (acceso por punto, corchetes, `getCollection`, escapes `\uXXXX` en colección y método, espacios, saltos y comentarios entre piezas, comas finales, `;` y comentarios alrededor, sentencias inocuas antes y después). `kind` y riesgos deben ser **idénticos** a la base.
  - Generación aleatoria (`mongo_generate.py`, semilla fija 20260607): 6000 scripts con etiqueta por construcción (filtros vacíos/específicos, `limit`, todas las operaciones, formas de acceso).
  - Mutaciones: 10 000 textos destruidos al azar (borrar, insertar, duplicar, intercambiar, truncar) que nunca deben lanzar, cumplir las invariantes y satisfacer un oráculo independiente: regex sobre el código sin strings ni comentarios que exige `WRITE`, `DROP`, `DDL`, `DELETE_WITHOUT_WHERE`... cuando aparece la llamada peligrosa.
  - Hostiles: 50 000 llaves, 200 000 corchetes, 300 000 caracteres en un string, 8 000 sentencias, NUL, sustitutos Unicode, tipos no `str`.
  - Rendimiento (solo `main()`): p99 por sentencia < 20 ms y 5000 sentencias < 10 s. Medido: p99 ~0.03 ms, 5000 sentencias en ~0.07 s.
- Cada corrida de `main()` agrega una línea a `evals/results.jsonl` (ignorado por git).
- Sabotaje: `tests/test_mongoparse_evals.py` quita cada riesgo del resultado y exige que el eval falle; a mano, quitar `DELETE_WITHOUT_WHERE` de `_delete` rompe 1540 de 18 734 evaluaciones.
