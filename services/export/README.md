<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Servicio export: exporta un resultado completo a CSV, JSON o NDJSON en streaming. -->
# export

Escribe un resultado completo (todas las páginas de una consulta) a un archivo con memoria acotada por página. Solo stdlib; los tipos `QueryResult` y `Column` vienen de `contracts`. No edita `services/tui` (que exporta solo las filas ya cargadas).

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
| cualquier otro | `str()` (si falla `repr()`, o `<NombreTipo>`) | igual |

Un tipo raro nunca lanza. Surrogates sueltos en texto se escriben como `?`.

## Atomicidad y destino

- Se escribe a `.tdb-export-*.tmp` (0600) en el mismo directorio, con `fsync`, y se confirma solo al terminar bien. Ante error, cancelación o `KeyboardInterrupt` se borra el temporal y no queda archivo parcial; un destino previo con `overwrite=True` queda intacto.
- Sin `overwrite` y destino existente: `ExportExists` sin tocar nada. La confirmación usa `os.link` (falla si otro proceso creó el destino mientras tanto); con `overwrite=True` usa `os.replace`.
- El destino final no puede ser un enlace simbólico ni un directorio (`ExportError`). El directorio padre se resuelve; los que falten se crean 0700 (los existentes no se tocan).
- El archivo final queda 0600.

## formula_guard

`formula_guard=True` antepone `'` a las celdas CSV de texto (y a los nombres de columna) que empiezan con `=`, `+`, `-`, `@`, tab o CR, para evitar inyección de fórmulas en hojas de cálculo. No toca números (`-5` entero, float o `Decimal` se escribe tal cual), solo valores `str`. Por defecto es `False` (el archivo reproduce el dato exacto); la tui debería activarlo al exportar para abrir en hojas de cálculo. No afecta a JSON/NDJSON.

## Límites

- Memoria: una página del driver más un trozo de 1000 filas convertidas. No se acumulan filas. Medido: pico de tracemalloc menor de 3 MB con 300 000 filas; 2 000 000 filas a CSV sin crecer el RSS (eval, límite 50 MB).
- No hay compresión, XLSX ni BOM. `None` y `""` son iguales en CSV.
- Las columnas de páginas posteriores a la primera se ignoran.

## Pruebas y eval

```bash
uv run pytest services/export -q -n 8              # puerta (~2 s)
uv run python services/export/evals/run_evals.py   # eval completo con rendimiento (~3 s)
```

`evals/run_evals.py`: 300 casos aleatorios (semilla fija) con valores hostiles, los 3 formatos, relectura con un parser independiente (CSV con parser RFC 4180 propio, JSON con `json`), ausencia de temporales, errores y cancelaciones inyectados, más 2 000 000 filas con pico < 50 MB (solo en `main()`, en un subproceso). Umbral 100 %. Resultados en `evals/results.jsonl` (ignorado por git).
