<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Servicio export: exporta resultados a CSV, JSON o NDJSON en streaming y serializa selecciones. -->
# export

Escribe un resultado completo (todas las páginas de una consulta) a un archivo con memoria acotada por página. Stdlib más `contracts` (`QueryResult`, `Column`, `ServerText`, `JsonText`). No edita `services/tui` (que exporta solo las filas ya cargadas).

## API

```python
from tdb_export import (
    FORMATS,
    ExportReport,
    ExportError,
    ExportCancelled,
    ExportExists,
    export_pages,
)

FORMATS = ("csv", "json", "ndjson")
rep = export_pages(
    pages,
    Path("salida.csv"),
    "csv",
    overwrite=False,
    cancel=None,
    on_progress=None,
    formula_guard=False,
    clock=time.monotonic,
)
# ExportReport(path, rows, bytes, seconds)
```

- `pages`: iterable perezoso de `QueryResult`. Las columnas se leen de CADA página (MongoDB puede ampliarlas, ver abajo); en SQL son constantes. Sin páginas o sin filas: CSV solo cabecera (vacío si no hubo ninguna página), JSON `[]`, NDJSON vacío.
- `cancel()`: se consulta al inicio de cada página, antes de cada trozo de 1000 filas y antes de confirmar el archivo. Si devuelve verdadero lanza `ExportCancelled`.
- `on_progress(filas)`: tras cada trozo de 1000 filas y al final (siempre con el total).
- Errores de `pages`, de `cancel` o de `on_progress` se propagan tal cual tras limpiar. Un `OSError` al escribir los datos también se propaga; los fallos de preparación y confirmación del archivo se envuelven en `ExportError`.
- Una fila con distinto número de valores que las columnas lanza `ExportError`.
- Si `pages` es un generador se cierra siempre (libera el cursor del driver).

## Columnas que cambian a mitad del resultado

Con colecciones MongoDB heterogéneas, las páginas posteriores pueden traer más columnas (las anteriores en el mismo orden, las nuevas al final). `export_pages` nunca descarta datos en silencio:

- `ndjson` y `json`: cada fila se escribe con todas las claves de SU página; las filas anteriores no llevan la clave nueva (en un documento es lo correcto).
- `csv`: la cabecera ya está escrita y no se reescribe. Si cambian las columnas lanza `ExportError` («aparecieron columnas nuevas a mitad del resultado: [claves]; exporta como NDJSON o JSON»; si no es solo ampliación, «las columnas cambiaron a mitad del resultado…»). El temporal se borra: no queda archivo parcial.
- SQL no cambia: la comparación de nombres por página es una comparación de listas, sin coste apreciable.

## Formatos

| Formato | Contenido |
|---|---|
| `csv` | RFC 4180, UTF-8 sin BOM, fin de línea `\r\n` estable, cabecera, comillas dobles solo cuando hace falta (comas, comillas, `\r`, `\n`). Nombres de columna repetidos se conservan. |
| `json` | Array de objetos escrito en streaming, un objeto por línea (`[`, filas separadas por `,`, `]`), siempre JSON válido. Claves en orden de columnas. |
| `ndjson` | Un objeto por línea (`\n`), sin envoltorio. |

Columnas repetidas en `json`/`ndjson`: la segunda `a` pasa a `a_2`, la tercera a `a_3`; si el sufijo ya existe se sigue (`a_2` existente -> `a_2_2`).

## Tipos

| Valor | CSV | JSON / NDJSON |
|---|---|---|
| `None` | celda vacía (indistinguible de `""`) | `null` |
| `bool` | `true` / `false` | `true` / `false` |
| `int` | decimal (enteros de más de 4300 dígitos: hex) | número |
| `float` | `repr`; `nan`, `inf`, `-inf` como texto | número; `nan`/`inf` -> `null` |
| `Decimal` | `str` | cadena (sin perder precisión) |
| `datetime`, `date`, `time` | ISO 8601 | ISO 8601 |
| `timedelta` | `H:MM:SS[.ffffff]` | igual |
| `bytes`, `bytearray`, `memoryview` | `0x` + hex | `base64:` + base64 |
| `UUID`, `Enum` | `str` / valor | igual |
| `list`, `tuple`, `set`, `dict` | JSON compacto en la celda | anidado (profundidad máx. 32) |
| `ArrayText` | texto del servidor (`{a,NULL}`) | anidado (`nested()`); el texto como cadena si no se puede leer |
| `JsonText` | texto del servidor, con sus espacios y saltos | el mismo JSON como fragmento, sin espacio fuera de las cadenas |
| cualquier otro | `str()` (si falla `repr()`, o `<NombreTipo>`) | igual |

Un tipo raro nunca lanza. Surrogates sueltos en texto se escriben como `?`.

### json, jsonb y arreglos de PostgreSQL

Llegan del driver como `JsonText` y `ArrayText` (`contracts`, subclases de `str`). MySQL y MongoDB no los usan.

- CSV, TSV y Markdown escriben el texto del servidor, que es lo que `COPY` acepta. En Markdown los saltos de un `json` salen como `<br>`.
- JSON y NDJSON salen anidados. Un `JsonText` no se relee: los números conservan todos sus dígitos (`12345678901234567890.123`) y un `json` con claves repetidas las conserva. Un escape como `\u00e9` queda como lo escribió el servidor.
- Solo se quitan espacio, tabulador, `\r` y `\n` fuera de las cadenas (el tipo `json` conserva saltos y romperían NDJSON). La expresión es posesiva: tiempo lineal.
- La fidelidad depende de que el texto sea JSON válido, como garantiza el servidor: no se valida al escribir.
- Un `JsonText` metido dentro de una lista o un `dict` se convierte con `nested()`.
- El escritor solo paga el armado manual en las filas que traen un `JsonText`; el resto sigue el mismo camino de siempre.

## Atomicidad y destino

- Se escribe a `.tdb-export-*.tmp` (0600) en el mismo directorio, con `fsync`, y se confirma solo al terminar bien. Ante error, cancelación o `KeyboardInterrupt` se borra el temporal y no queda archivo parcial; un destino previo con `overwrite=True` queda intacto.
- Sin `overwrite` y destino existente: `ExportExists` sin tocar nada. La confirmación usa `os.link` (falla si otro proceso creó el destino mientras tanto); con `overwrite=True` usa `os.replace`.
- El destino final no puede ser un enlace simbólico ni un directorio (`ExportError`). El directorio padre se resuelve; los que falten se crean 0700 (los existentes no se tocan).
- El archivo final queda 0600.

## formula_guard

`formula_guard=True` antepone `'` a las celdas CSV de texto (y a los nombres de columna) que empiezan con `=`, `+`, `-`, `@`, tab o CR, para evitar inyección de fórmulas en hojas de cálculo. No toca números (`-5` entero, float, `Decimal` o un `jsonb` numérico se escribe tal cual), solo valores `str`, incluido el resto del texto del servidor. Por defecto es `False` (el archivo reproduce el dato exacto); la tui debería activarlo al exportar para abrir en hojas de cálculo. No afecta a JSON/NDJSON.

## Copiar una selección (portapapeles)

```python
from tdb_export import COPY_FORMATS, render_selection

COPY_FORMATS == ("csv", "tsv", "json", "ndjson", "markdown")
render_selection(columns, rows, fmt, *, headers=True, null_text="", guard=False) -> str
```

Serializa en memoria un conjunto pequeño de filas (`columns: Sequence[str]`, `rows: Sequence[Sequence[Any]]`). Usa las mismas conversiones que la exportación a archivo (ver «Tipos»). `FORMATS` no cambia: `tsv` y `markdown` solo existen aquí.

La salida no añade salto de línea final y separa las líneas con `\n` en todos los formatos. Los saltos dentro de un valor se conservan entre comillas en CSV/TSV. Los surrogates sueltos salen como `?`.

| Formato | Contenido | `headers` | `null_text` | `guard` | Sin filas |
|---|---|---|---|---|---|
| `csv` | comillas del módulo `csv` | sí | sí | sí | cabecera (cadena vacía sin ella) |
| `tsv` | igual con tabulador; va entre comillas el valor con tabulador, `\r`, `\n` o comilla | sí | sí | sí | cabecera (cadena vacía sin ella) |
| `json` | array de objetos, un objeto por línea; NULL es `null` | ignora | ignora | ignora | `[]` |
| `ndjson` | un objeto por línea | ignora | ignora | ignora | cadena vacía |
| `markdown` | tabla GitHub | siempre presente | sí; si es `""` usa `NULL` | ignora | cabecera y separador |

- `guard` es el mismo de `formula_guard`: actúa sobre valores de texto y encabezados. **No se aplica a `null_text`**: lo elige el usuario, no viene de la base, y representaciones comunes como `-` quedarían como `'-`. Un `null_text` con delimitador, comilla o salto sí va entre comillas.
- Con una sola columna, una celda vacía (NULL con `null_text=""`, o texto vacío) sale como `""`, igual que en el archivo: así el módulo `csv` distingue una fila vacía de ninguna fila.
- `markdown` escapa `\` como `\\` y `|` como `\|` en valores, encabezados y `null_text`. `\r\n`, `\r`, `\n` y los demás separadores de línea de `str.splitlines` (U+2028 incluido) pasan a `<br>`. No escapa HTML ni otra sintaxis Markdown: el visor interpreta `<b>`, `**x**` o enlaces que traiga un valor. GitHub recorta los espacios de los extremos de cada celda.
- `columns` vacío, `fmt` desconocido o una fila con distinto número de valores: `ExportError`, sin salida parcial.
- No impone tope de tamaño: lo aplica quien copia.

## Límites

- Memoria: una página del driver más un trozo de 1000 filas convertidas. No se acumulan filas. Medido: pico de tracemalloc menor de 3 MB con 300 000 filas; 2 000 000 filas a CSV sin crecer el RSS (eval, límite 50 MB).
- No hay compresión, XLSX ni BOM. `None` y `""` son iguales en CSV.
- Las columnas de páginas posteriores a la primera se ignoran.

## Pruebas y eval

```bash
uv run pytest services/export -q -n 8              # puerta (~2 s)
uv run python services/export/evals/run_evals.py   # eval completo con rendimiento (~3 s)
```

`evals/run_evals.py`: 300 casos aleatorios (semilla fija) con valores hostiles, los 3 formatos de archivo, una selección hostil en cada formato de portapapeles, relectura con un parser independiente (CSV con parser RFC 4180 propio, JSON con `json`), ausencia de temporales, errores y cancelaciones inyectados, 200 filas de `JsonText`/`ArrayText` con espacio aleatorio contra un fragmento armado token a token, más 2 000 000 filas con pico < 50 MB (solo en `main()`, en un subproceso). Umbral 100 %. Resultados en `evals/results.jsonl` (ignorado por git).
