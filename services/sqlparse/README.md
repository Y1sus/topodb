<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
# sqlparse

Separa scripts SQL en sentencias y clasifica cada una por riesgo. El `guard` decide la acción a partir de `Statement.kind` y `Statement.risks`. Paquete `tdb_sqlparse` (`src/tdb_sqlparse/`), dependencia externa única: `sqlglot==30.33.0`. Habla con el resto solo vía `tdb_contracts` (`Statement`, `StatementKind`, `Risk`, `Engine`).

**Principio rector: falla cerrado.** Si no se puede clasificar con certeza, el resultado lleva `Risk.UNCLASSIFIED`. `UNCLASSIFIED` siempre se **suma** a los riesgos que sí se conocen, nunca los reemplaza (una política puede mapear `unclassified` a una acción más débil que `drop`).

## API

```python
from tdb_sqlparse import parse_script, prepared_dependencies, resolve_prepared
parse_script(sql: str, engine: Engine) -> tuple[Statement, ...]
resolve_prepared(statements, engine) -> tuple[Statement, ...]
prepared_dependencies(statements, engine) -> dict[int, tuple[int, ...]]
```

`resolve_prepared` y `prepared_dependencies` son puras y solo actúan en MySQL y MariaDB (ver [Cadenas PREPARE](#cadenas-prepare-mysql-y-mariadb)). `parse_script` nunca resuelve nada.

- `mysql` y `mariadb` usan el dialecto `mysql` de sqlglot; `postgresql` usa `postgres`.
- Solo lanza `TypeError` si `sql` no es `str` (y `ValueError` si `engine` no es un `Engine`). Cualquier SQL malformado, `RecursionError` o fallo de sqlglot produce `UNCLASSIFIED`, nunca una excepción.
- **Invariante:** `Statement.text == sql[start:end]`, exacto (es lo que el driver envía). `start` salta el espacio inicial, `end` termina antes del delimitador y sin espacio final. Los rangos van en orden y no se solapan. Las sentencias vacías (solo `;`, espacios o comentarios) se omiten. Los comentarios iniciales quedan dentro del texto. `text` nunca se modifica; la clasificación se calcula sobre una copia sin comentarios.
- `risks` sale sin repetidos y en el orden de declaración de `Risk`; `tables` son nombres calificados (`db.tabla`) sin alias de CTE, únicos y ordenados.

## Estructura

| Archivo | Responsabilidad |
|---|---|
| `_lexer.py` | Escáner de caracteres propio: cortes, spans de strings/comentarios, `DELIMITER`, dollar quoting, comentarios anidados, quitar comentarios y desenvolver ejecutables |
| `_script.py` | Segmentación, ambigüedad entre interpretaciones, cruce con el tokenizador de sqlglot, regiones |
| `_classify.py` | `kind`, riesgos y tablas: AST de sqlglot más tabla propia por primera palabra clave |
| `_predicate.py` | Plegado de constantes para saber si un `WHERE` es siempre verdadero |
| `_strict.py` | Tokenizador cerrado para formas exactas: `DO` inerte, `DEALLOCATE`/`DROP PREPARE` y los eslabones de una cadena |
| `_prepared.py` | Resolución de `SET`/`PREPARE`/`EXECUTE` y dependencias de ejecución |

## Separación léxica

El separador no confía en sqlglot para cortar. Respeta por dialecto:

- Strings `'..'` con `''`; en MySQL escape con backslash (activo por defecto). `"..."` y backticks (`` ` `` solo MySQL, `""`/` `` ` de escape).
- PostgreSQL: strings estándar sin escape con backslash, `E'..'` con backslash, dollar quoting `$tag$...$tag$` (la etiqueta no puede seguir a un carácter de identificador; `$1` es parámetro), comentarios de bloque anidados.
- `--` (en MySQL exige espacio, control o fin después; `--x` no es comentario), `#` solo MySQL, `/* */`.
- MySQL: directiva `DELIMITER xx` al inicio de línea y fuera de una sentencia; cambia el delimitador y no se emite. Los cuerpos con `;` caben en una sola sentencia. Un delimitador inválido (vacío, con comillas, backslash, `#`, `--` o `/*`) hace que la línea se trate como texto.
- Los comentarios ejecutables (`/*!NNNNN`, `/*!`, `/*M!NNNNN`) cuentan como contenido: una sentencia hecha solo de uno se emite.

### Ambigüedad = falla cerrado

El mismo script se escanea bajo todas las lecturas plausibles y se comparan los spans y los cortes:

| Dialecto | Lecturas |
|---|---|
| MySQL/MariaDB | backslash activo / `NO_BACKSLASH_ESCAPES` (y `"` como identificador); comentario ejecutable termina en el primer `*/` / termina fuera de comillas |
| PostgreSQL | `standard_conforming_strings` activo / apagado |

Solo se corre la lectura alterna si el script contiene un backslash o un comentario ejecutable (si no, es imposible que difieran). Además se cruzan los `;` del escáner con los de `sqlglot.tokenize` por bloques (se exime lo que está bajo un `DELIMITER` distinto de `;`); una excepción del tokenizador cuenta como discrepancia.

Si las lecturas difieren, las sentencias afectadas se funden en **una región** que cubre el texto completo de todas las lecturas. Su resultado: `kind=OTHER`, `UNCLASSIFIED` más la unión de los riesgos de cada fragmento de cada lectura. Así `'a\'; DROP TABLE t; --'` nunca oculta el `DROP`. Consecuencia práctica: en MySQL, `'it\'s'` es ambiguo y sale `UNCLASSIFIED`. Escribir `'it''s'` evita la ambigüedad.

## Clasificación

1. Se quitan los comentarios (cada uno pasa a un espacio, así `DELETE /* WHERE x */ FROM t` sigue siendo un `DELETE` sin `WHERE`) y se desenvuelven los ejecutables (se asume que se ejecutan sea cual sea la versión). Un ejecutable pegado a una palabra, sin cerrar o anidado en exceso es `UNCLASSIFIED`.
   **Lecturas múltiples (MySQL/MariaDB):** el texto se clasifica bajo todas las lecturas plausibles y se toma la unión de riesgos y el `kind` más severo; si los riesgos difieren, se suma `UNCLASSIFIED`. Las lecturas son: (a) ejecutables desenvueltos o (b) inertes como comentario (`/*M!` es comentario en MySQL, `/*!NNNNN` depende de la versión: un ejecutable que añade un `WHERE` no puede relajar el resultado).
   **Léxica única (MySQL/MariaDB):** la decisión comentario / no comentario la toma solo el escáner (la léxica del servidor). Un `--` que no abre comentario (no va seguido de espacio, control o fin) se emite como `- -` antes de quitar comentarios, para que reemplazar un comentario por un espacio no fabrique un `-- ` que sqlglot lea como comentario (`1--/* */ 1 OR 1=1` es `1 - - 1 OR 1=1`). `--` + espacio/tab/salto/fin y `#` son comentarios; dentro de strings nada cambia. En PostgreSQL `--` siempre es comentario. Consecuencia: casi todo comentario ejecutable que cambia el resultado sale `UNCLASSIFIED`.
2. Si queda más de una sentencia (por ejemplo `;` dentro de un ejecutable): unión de riesgos, `kind=OTHER` y `UNCLASSIFIED`.
3. Por primera palabra clave: las conocidas se resuelven con tabla propia (abajo); `SELECT/WITH/VALUES/TABLE/(`, `INSERT/UPDATE/DELETE/MERGE/CREATE/ALTER/DROP/TRUNCATE/COMMENT` pasan por el AST de sqlglot.
4. En el AST se recorren **todos** los nodos (CTE, subconsultas, UNION): una escritura oculta en un `WITH` suma `WRITE` y su riesgo aunque la raíz sea `Select`. `Command`, `None`, error de parseo, árbol vacío o raíz desconocida caen a la tabla propia más `UNCLASSIFIED`.
5. Si la sentencia es muy grande (más de 512 000 caracteres) o anida más de 200 paréntesis, no se llama a sqlglot: primera palabra clave más `UNCLASSIFIED`.

### `kind`

| Valor | Cuándo |
|---|---|
| `SELECT` | Lectura **pura**: `SELECT`, `SHOW`, `DESCRIBE`, `EXPLAIN` sin `ANALYZE`, sin ningún nodo de escritura. `SELECT ... INTO @var` es lectura |
| `INSERT` / `UPDATE` / `DELETE` | Sentencia principal; también `REPLACE`, `LOAD DATA`, `COPY FROM`, `SELECT INTO tabla` (INSERT); una escritura oculta en CTE toma el kind de la primera escritura encontrada |
| `DDL` | `CREATE`, `ALTER`, `DROP`, `TRUNCATE`, `RENAME`, `GRANT`, `REVOKE`, `COMMENT`, `CREATE/ALTER/DROP USER|ROLE`, procedimientos/triggers con cuerpo `BEGIN..END` |
| `OTHER` | `MERGE`, `USE`, `SET`, transacciones, mantenimiento, `INTO OUTFILE`, regiones ambiguas, todo lo opaco |

### Riesgos

| Riesgo | Se añade cuando |
|---|---|
| `DELETE_WITHOUT_WHERE` | Cualquier nodo `Delete` del árbol sin `WHERE` o con `WHERE` siempre verdadero. `LIMIT`/`ORDER BY` solos no cuentan como `WHERE`. También `MERGE ... ON <tautología> ... THEN DELETE` |
| `UPDATE_WITHOUT_WHERE` | Igual con `Update` (incluye `UPDATE ... JOIN` sin `WHERE`). `ON DUPLICATE KEY UPDATE` / `ON CONFLICT DO UPDATE` no cuentan |
| `SELECT_WITHOUT_WHERE_OR_LIMIT` | Select de nivel superior (o cada rama de un `UNION` sin `LIMIT` propio) con `FROM` (no `SELECT 1`, ni `FROM DUAL`), sin `WHERE` efectivo y sin `LIMIT`/`FETCH FIRST` (`LIMIT ALL` y `LIMIT NULL` no limitan; `OFFSET` solo, tampoco) |
| `DROP` | `Drop` como sentencia (`ALTER TABLE .. DROP COLUMN` no cuenta). Implica `DDL` y `WRITE` |
| `TRUNCATE` | `TRUNCATE`. Implica `DDL` y `WRITE` |
| `DDL` | `CREATE/ALTER/RENAME/GRANT/REVOKE/COMMENT/USER/ROLE` y también `DROP`/`TRUNCATE`. Implica `WRITE` |
| `WRITE` | Cualquier DML/DDL, `INTO` a tabla/archivo, escritura oculta en CTE, `REPLACE`, `LOAD`, `COPY`, `MERGE`, mantenimiento (`VACUUM`, `OPTIMIZE`, `ANALYZE TABLE`...), `SET GLOBAL/PERSIST/PASSWORD` |
| `UNCLASSIFIED` | Todo lo que no se pudo clasificar con certeza (reglas abajo) |

`WHERE` siempre verdadero: `1=1`, `TRUE`, `1`, `-1`, `'a'='a'`, `x=x`, `NOT FALSE`, `OR` con un operando siempre verdadero, `AND` con todos verdaderos, `1 IN (1)`, `BETWEEN`/`LIKE` con constantes, aritmética simple, paréntesis, mayúsculas, `IS NOT DISTINCT FROM`/`<=>`. En MySQL los strings se comparan sin distinguir mayúsculas ni espacios finales. Un predicado sin columnas, funciones ni subconsultas que no se pueda plegar (por ejemplo `@v`, `?`) se trata como siempre verdadero.

### Tabla propia por primera palabra clave

| Palabra | Resultado |
|---|---|
| `SHOW`, `DESCRIBE`/`DESC` y `EXPLAIN` sin `ANALYZE` | `SELECT`, sin riesgos (no ejecutan) |
| `EXPLAIN`/`ANALYZE` con cualquier combinación de opciones (`FORMAT=JSON\|TRADITIONAL\|TREE`, `EXTENDED`, `PARTITIONS`, `(ANALYZE, FORMAT JSON, ...)`): se quitan y se localiza la sentencia interna; `ANALYZE FORMAT=... <no-dml>` es `UNCLASSIFIED`. `EXPLAIN ANALYZE`, `DESC ANALYZE`, `ANALYZE <dml>` (MariaDB) | **Ejecutan**: se clasifica la sentencia interna recursivamente y hereda sus riesgos. `ANALYZE false` también se trata como ejecución |
| `USE`, `BEGIN`, `START TRANSACTION`, `COMMIT`, `ROLLBACK`, `SAVEPOINT`, `RELEASE`, `END`, `ABORT`, `SET` | `OTHER`, sin riesgos (`SET GLOBAL/PERSIST/PASSWORD` suma `WRITE`) |
| `SET STATEMENT ... FOR <sentencia>` (MariaDB: ejecuta la sentencia) | `OTHER` + `UNCLASSIFIED` + riesgos por palabra clave |
| MySQL/MariaDB: `DO` con solo literales y operadores (palabras permitidas: `NULL TRUE FALSE UNKNOWN AND OR XOR NOT IS DIV MOD`) y `DEALLOCATE PREPARE n` / `DROP PREPARE n` exactos | `OTHER`, sin riesgos |
| `GRANT`, `REVOKE`, `RENAME`, `CREATE/ALTER/DROP USER|ROLE` | `DDL` + `WRITE` (+ `DROP`) |
| `REPLACE` | `INSERT` + `WRITE` (las tablas salen de reescribirlo como `INSERT`) |
| `LOAD DATA`/`LOAD XML`, `COPY .. FROM` | `INSERT` + `WRITE` |
| `COPY .. TO`, `COPY .. PROGRAM` | `OTHER` + `WRITE` + `UNCLASSIFIED` |
| `VACUUM`, `OPTIMIZE`, `REPAIR`, `REINDEX`, `CLUSTER`, `REFRESH`, `FLUSH`, `CHECK`, `ANALYZE TABLE` | `OTHER` + `WRITE` |
| `CALL`, cualquier otro `DO` o `DEALLOCATE` (todos en PostgreSQL), `EXECUTE` y `PREPARE` (salvo lo que resuelva `resolve_prepared`), `LOCK`, `HANDLER`, `KILL`, `RESET`, `START SLAVE`, `LOAD` genérico, cualquier palabra desconocida | `OTHER` + `UNCLASSIFIED` |

Si el AST no es confiable, la palabra clave aporta los riesgos que implica (`DELETE` sin parsear: `DELETE_WITHOUT_WHERE` + `WRITE`; `DROP`: `DROP` + `DDL` + `WRITE`) y se suma `UNCLASSIFIED`. Un `SELECT/WITH` que no parsea nunca cae a "lectura": es `OTHER` + `UNCLASSIFIED`, más `WRITE` si aparece `INTO` que no sea `@var` y `SELECT_WITHOUT_WHERE_OR_LIMIT` si tiene `FROM` y ningún `LIMIT`/`FETCH` (no puede evaluar el `WHERE`). Si falla el propio clasificador (excepción inesperada), `implied_risks` suma por palabra clave (regex sin análisis, sobre-marca a propósito) los riesgos que implican `DELETE`, `UPDATE`, `DROP`, `TRUNCATE`, `CREATE`, `INSERT`, `INTO`... junto con `UNCLASSIFIED`.

## Cadenas PREPARE (MySQL y MariaDB)

El patrón idempotente de migraciones (`SET @s := IF(@c = 0, 'ALTER ...', 'DO 1'); PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;`) se clasifica por lo que de verdad se ejecutará. `resolve_prepared` recibe **las sentencias que se van a ejecutar, en orden** (la sesión lo llama después de elegir el alcance), así un `EXECUTE st` suelto no hereda un `PREPARE` que no corre.

Formas aceptadas; todo lo demás queda `UNCLASSIFIED`:

| Eslabón | Forma exacta |
|---|---|
| Origen | `SET @v := <expr>` (o `=`), una sola asignación. `<expr>`: `'literal'`, `IF(cond, 'a', 'b')` o `CASE [operando] WHEN ... THEN 'a' ... ELSE 'z' END` con todas las ramas literales |
| `cond` | `@variable` o número, comparaciones (`= <> != < <= > >= <=>`), `IS [NOT] NULL`, `NOT`, `AND`, `OR`, `XOR`, `&&`, `\|\|` y paréntesis (hasta 32 niveles) |
| Preparar | `PREPARE n FROM @v` **inmediatamente** después de ese `SET`, o `PREPARE n FROM 'literal'` |
| Ejecutar | `EXECUTE n [USING @a, ...]` **inmediatamente** después de ese `PREPARE` |

- Nombres `[A-Za-z_][A-Za-z0-9_]*` sin distinguir mayúsculas; `immediate`, `from`, `using` y `prepare` no valen como nombre de sentencia.
- Cada literal: comillas simples, sin barras invertidas, comillas dobles, `/*!`, `/*M!` ni `/*+`. En los eslabones solo se admiten comentarios normales; fuera de literales y comentarios, ni backticks ni caracteres no ASCII, y en ningún sitio caracteres de control.
- El texto de cada rama debe ser exactamente una sentencia (sin `;` final), empezar por `SELECT WITH INSERT UPDATE DELETE REPLACE CREATE ALTER DROP TRUNCATE RENAME SHOW DO`, no gestionar usuarios ni roles (el historial no redacta contraseñas dentro de un literal), llevar solo ASCII fuera de comillas y comentarios y clasificar sin `UNCLASSIFIED` (cuenta un nivel de anidación). La lista es cerrada porque MariaDB deja preparar `USE`, `SET STATEMENT` y casi todo.
- Resultado: el `PREPARE` queda sin riesgos; el `EXECUTE` toma la **unión** de riesgos y tablas de todas las ramas (sin evaluar la condición) y el `kind` más severo. Una rama `DROP TABLE` bloquea el script si la política bloquea `drop`. En `read_only` el `PREPARE` (`kind = other`) sigue bloqueado.
- `text`, `start` y `end` no cambian; resolver dos veces da lo mismo.

`prepared_dependencies` dice qué sentencia no puede enviarse si otra falló: `EXECUTE n` depende del último `PREPARE n`; `PREPARE ... FROM @v`, `EXECUTE ... USING @a` y la condición del `SET` que alimenta un `PREPARE` dependen de la última sentencia que asignó cada variable. Cubre también las cadenas sin resolver (corren si la política solo pide confirmar) y sobre-aproxima: en la duda aborta antes.

Siguen bloqueados a propósito: `PREPARE ... AS`, `EXECUTE` y `DO` de PostgreSQL; `EXECUTE IMMEDIATE` de MariaDB; `CONCAT` u otra función como origen; variables o columnas como rama; `ELSE` ausente o `NULL`; `SELECT @v := ...` e `INTO @v` como origen; asignaciones múltiples; cualquier sentencia intercalada; repetir `EXECUTE`.

## Límites conocidos

- **Conversión de charset.** El analizador asume `utf8mb4`, que fija el driver. Si un script cambia `character_set_client` o `character_set_connection` (`SET NAMES gbk`), el servidor puede leer los bytes de otra forma, igual que en cualquier sentencia. Por eso lo preparado debe ser ASCII fuera de comillas y comentarios.

- **Predicados indecidibles.** Un `WHERE` con columnas, funciones o subconsultas cuenta como legítimo aunque sea siempre verdadero en la práctica (`id > 0`, `id IS NOT NULL`, `COALESCE(1,1)=1`, `ABS(1)=1`, `a=a+0`, `EXISTS (SELECT 1)`).
- **Funciones con efectos en un `SELECT`** (`pg_terminate_backend`, `pg_sleep`, `SLEEP`, `lo_import`, `nextval`, funciones propias) no se detectan: `SELECT pg_terminate_backend(pid)` es una lectura. `SELECT ... FOR UPDATE` también.
- **Versión de los comentarios ejecutables.** Se clasifican ambas lecturas (ejecutado e inerte) y se une; ver Lecturas múltiples. `/*M!` es comentario en MySQL y se ejecuta en MariaDB: se cubren las dos.
- **Cuerpos de procedimientos.** Un `CREATE PROCEDURE/FUNCTION/TRIGGER/EVENT` bajo `DELIMITER` cuyo texto termina en `END` se clasifica como `DDL` sin mirar el cuerpo. Si dentro hay más sentencias fuera del `BEGIN..END` pero el texto sigue acabando en `END`, no se ven. Sin `END` final: unión de riesgos más `UNCLASSIFIED`.
- **Ambigüedad conservadora.** Cualquier backslash que cambie el corte marca la región `UNCLASSIFIED`, aunque el servidor real tenga un modo concreto. `E'..'` de PostgreSQL no es ambiguo.
- **Tamaño y profundidad.** Sentencias de más de 512 000 caracteres o con más de 200 paréntesis anidados salen `UNCLASSIFIED` sin pasar por sqlglot.
- **Fin de línea.** En MySQL `#` y `--` terminan solo en `\n`; en PostgreSQL también en `\r`. Los espacios Unicode (NBSP) no son separadores para el escáner (sqlglot sí los acepta).
- **Efecto global.** Al importar el paquete se sube el nivel del logger `sqlglot` a CRITICAL (para silenciar el aviso "falling back to Command"); afecta a cualquier otro uso de sqlglot en el mismo proceso.
- **Memoria.** La clasificación se cachea (`lru_cache`, 4096 entradas) solo para textos de hasta 4096 caracteres; los más grandes no se guardan.
- **Ámbito.** Solo SQL (MySQL, MariaDB, PostgreSQL). MongoDB tendrá su propio clasificador en la Fase 5.
- El contrato `Statement.from_dict` rechaza `\n`, `\r` y NUL en `text`: un `Statement` de varias líneas no hace ida y vuelta por `from_dict` (los dataclasses que produce `parse_script` sí son válidos).

## Pruebas y evals

```bash
uv run ruff format services/sqlparse && uv run ruff check services/sqlparse
uv run pytest services/sqlparse -q                 # puerta: ~1600 pruebas, ~1.6 s en total, sin red
uv run python services/sqlparse/evals/run_evals.py # eval completo con rendimiento
```

- Puerta (`tests/test_sqlparse_*.py`): separación, rangos (propiedad `text == sql[start:end]` sobre scripts aleatorios), ambigüedad, ejecutables, riesgos por dialecto, tautologías (50+), escrituras ocultas, EXPLAIN, opacos, hostiles (1 MB de `(`, NUL, Unicode raro).
- Eval (`evals/run_evals.py`), umbral 100 %:
  - Corpus etiquetado a mano en `evals/corpus/*.toml` (520 casos, 1250 evaluaciones caso x motor): sql, motores y, por sentencia, `kind`, riesgos exactos y tablas.
  - Metamórfico (`evals/variants.py`): 41 sentencias base peligrosas (DELETE/UPDATE sin WHERE, DROP, TRUNCATE, DDL, CTE con escritura, tautologías, EXPLAIN ANALYZE, COPY, MERGE...) y 24 variantes determinísticas por base y motor (mayúsculas, espacios, tabuladores, saltos de línea, `/**/`, `-- x`, `#x`, comentario inicial y final, `;` final, comentario ejecutable total y parcial, sentencia inocua antes y después, `WHERE 1=1`/`TRUE`/`'a'='a'`). El riesgo de la variante debe contener los de la base y el `kind` ser igual; lo que no se pueda clasificar debe ser `UNCLASSIFIED`. Umbral: 0 evasiones.
  - Propiedad: `text == sql[start:end]`, rangos ordenados, riesgos únicos y en orden, en todo el corpus y variantes.
  - Cadenas PREPARE: cada base peligrosa de MySQL, envuelta en 5 formas y 2 motores, conserva sus riesgos en el `EXECUTE` o sale `UNCLASSIFIED` (y al menos la mitad se resuelve). Umbral: 0 evasiones.
  - Rendimiento (solo en `main()`, no en la puerta): p50/p99 por sentencia y un script de 5000 sentencias. Umbrales generosos: p99 < 50 ms por sentencia, script < 30 s. Medido: p99 ~0.3 ms, 5000 sentencias ~0.8 s.
- Cada corrida de `main()` agrega una línea a `evals/results.jsonl` (ignorado por git).
