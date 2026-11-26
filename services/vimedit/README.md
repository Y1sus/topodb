<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
# vimedit

Motor de edición modal estilo vim para el editor de la tui (modo opcional «vim» frente a «normal»). Es puro: sin Textual, sin E/S y sin dependencias. Recibe teclas y devuelve eventos. La tui lo integra con `tdb_tui.vim_mode.VimBridge` (`alt+v`); el reparto de teclas con la aplicación y los límites de la integración están en [tui, «Modo vim»](../tui/README.md#modo-vim).

## API (`tdb_vimedit`)

```python
VimEngine(text: str = "", cursor: tuple[int, int] = (0, 0))
engine.feed(key: str) -> list[Event]
```

Las teclas usan los nombres de Textual (`"escape"`, `"enter"`, `"backspace"`, `"tab"`, `"ctrl+r"`, `"ctrl+v"`, `"left"`, ...); letras y símbolos van como carácter (`"space"` equivale a `" "`).

| Propiedad | Contenido |
|---|---|
| `text` | texto completo |
| `cursor` | `(fila, columna)` desde 0; en inserción la columna puede ser `len(línea)`, en Visual también |
| `mode` | `NORMAL`, `INSERT`, `VISUAL`, `VISUAL_LINE`, `COMMAND`, `REPLACE` |
| `selection` | `((fila, col), (fila, col))` ordenado e inclusivo en Visual; si no, `None`. En `VISUAL_LINE` cuentan solo las filas |
| `pending` | comando en curso (`2d`, `"a`) |
| `cmdline`, `cmdkind` | texto tras `:`, `/` o `?`, y cuál de los tres |
| `message` | estado o error |
| `recording` | registro de la macro en grabación o `None` |
| `registers` | `dict[str, str]`; los de líneas terminan en `\n` |
| `internal_errors` | fallos internos atrapados (las pruebas exigen que esté vacía) |

Eventos (dataclasses frozen): `TextChanged`, `CursorMoved`, `ModeChanged(mode)`, `SaveRequested`, `QuitRequested(force)`, `ExecuteRequested`, `Beep`.

- `feed` nunca lanza. Un error interno devuelve `Beep`, deja el motor en Normal y lo anota en `internal_errors`.
- El motor no sabe si el buffer está guardado: `:q` emite `QuitRequested(False)` y la tui decide; `:q!` emite `force=True`.
- `ExecuteRequested` solo sale de `:run`. En la tui, `ctrl+enter`, `f5` y los demás atajos son de la aplicación y no llegan a `feed`; no hay `<leader>`.

Auxiliares: `tdb_vimedit.notation.parse_keys("2dw<Esc>")` / `format_keys`, y `tdb_vimedit.replay.replay(text, cursor, tokens)`.

## Teclas soportadas

| Grupo | Teclas |
|---|---|
| Movimiento | `h j k l`, flechas, `<Space>`, `<BS>`, `w W b B e E ge gE`, `0 ^ $ g_ \|`, `+ - _ <CR>`, `gg G {n}G`, `f F t T ; ,`, `%`, `{n}%`, `{ }` |
| Contadores | `3w`, `2dd`, `d3w`, `2d3w` |
| Operadores | `d c y > < g~ gu gU` con movimientos, búsquedas (`d/x<CR>`) y objetos |
| Objetos de texto | `iw aw iW aW i" a" i' a' i` `` ` `` `a` `` ` `` `i( a( ib ab i[ a[ i{ a{ iB aB i< a< ip ap` |
| Dobles y atajos | `dd cc yy >> << g~~ guu gUU`, `D C Y` (`Y` es `y$`, como nvim), `x X s S` |
| Edición | `r{c}`, `r<CR>`, `~`, `J`, `gJ`, `p P`, `u`, `<C-r>`, `.` |
| Registros | `"a`-`"z` (mayúscula añade), `"0`, `"1`-`"9`, `"-`, `"_`, `""` |
| Insertar | `i a I A o O R` (con contador, salvo `R`) |
| Visual | `v V`, movimientos, búsquedas, `o`, `d x c s y D X C S Y R > < ~ u U J r{c} :`, `.` repite el operador |
| Búsqueda | `/ ?`, `n N`, `* #` |
| Línea de comandos | `:w :q :q! :wq :x :{n} :run :noh`, `:[rango]s/a/b/[g][i]`, `:[rango]d`, `:[rango]y` |
| Rangos | `%`, `n`, `n,m`, `.`, `$`, `+n`, `-n`, `'<,'>` |
| Macros | `q{reg}` ... `q`, `{n}@{reg}`, `@@`; un comando que falla aborta la macro |
| Salida | `ZZ`, `ZQ` |

En inserción: texto, `<Esc>` (retrocede una columna), `<CR>` con sangría automática, `<BS>`, `<Tab>`, flechas, `<Home>`, `<End>`, `<C-w>`, `<C-u>`, `<C-v>`, `<C-r>{reg}`.

### Opciones fijas

Equivalen a los valores por defecto de nvim más `shiftwidth=4` y `expandtab`: `autoindent`, `smarttab`, `tabstop=8`, `nostartofline`, `wrapscan`, sin `ignorecase`.

### Patrones de búsqueda y `:s`

Subconjunto del modo `magic`: literales, `.`, `*`, `^`, `$`, `[...]`, `\<`, `\>`, `\s`, `\w`, `\d`. Lo demás se toma literal. Sin grupos ni alternancia, con máximo 4 cuantificadores y 200 caracteres: no hay ReDoS. Un patrón inválido se busca como texto literal. Las líneas de más de 20 000 caracteres no se buscan. En el reemplazo: `&`, `\&`, `\t`; sin `\1`, `\r` ni `~`.

## No soportado (`Beep` y mensaje, o sin efecto)

Bloque visual (`<C-v>`), objetos de texto en Visual (`viw`), pegar en Visual, marcas (`m`, `'`), desplazamientos de búsqueda (`/x/e`), ventana de comandos (`q:`, `q/`, `q?`), comandos `z`, `H M L`, scroll, `U`, `&`, `( )`, `gv`, `<C-a>`, `<C-x>`, `:g`, `:set` y el resto de `ex`.

## Divergencias conocidas con nvim

El eval acepta solo estas dos, y solo si difiere el cursor (texto y registros iguales):

| Nombre | Caso |
|---|---|
| `undo-cursor-c-multilinea` | tras deshacer un `c` de varias líneas, nvim guarda varias entradas y coloca el cursor según la primera |
| `cursor-punto-shift-visual` | al repetir con `.` un `>`/`<` de Visual, nvim usa la columna deseada anterior a Visual |

Fuera de lo que genera el eval (el comportamiento puede no coincidir):

- `g~ gu gU` con una región vacía (`g~0` en la columna 0): nvim aplica una regla propia; aquí no cambia nada. El generador los usa solo con `w W e E $ j k G }` y objetos.
- `<C-w>` y `<C-u>` en inserción combinados con contadores, y las flechas en inserción (vim parte el deshacer; aquí la sesión es una sola entrada).
- `J` no quita líderes de comentario (el oráculo corre sin el indicador `j` de `formatoptions`).
- `%` no distingue paréntesis dentro de comillas o comentarios; el eval lo prueba en textos sin comillas.
- Columnas por carácter Unicode. El oráculo usa solo ASCII (nvim cuenta bytes) y sin tabuladores en el texto inicial.
- `3R` ignora el contador.

## Estructura

| Archivo | Contenido |
|---|---|
| `engine.py` | estado, analizador de comandos, operadores, deshacer, registros, macros |
| `words.py` | movimientos por palabra, párrafo y paréntesis |
| `textobj.py` | objetos de texto |
| `search.py` | traducción segura de patrones y búsqueda |
| `ex.py` | rangos y comandos `:` |
| `events.py`, `notation.py`, `replay.py` | eventos, notación de teclas y reproducción |

## Pruebas y eval

```bash
uv run pytest -q services/vimedit -n 8                     # puerta, sin nvim, <2 s
uv run python services/vimedit/evals/run_evals.py          # eval contra nvim, umbral 100 %
uv run python services/vimedit/evals/run_evals.py --cases 2000 --seed 7 --show 5 --min
uv run python services/vimedit/evals/run_evals.py --write-corpus   # regenera tests/corpus.toml
uv run pytest -q services/vimedit -m eval                  # muestra corta del eval
```

- Puerta: 60 casos fijos con el resultado generado por nvim (`tests/corpus.toml`), invariantes con entrada aleatoria (no lanza, cursor dentro del texto, deshacer restaura) y comportamiento de eventos, modos y comandos.
- Eval: `evals/gen.py` genera casos con semilla fija y `evals/oracle.py` los ejecuta en `nvim --headless -u NONE` con tope de 10 s por caso. Compara texto, cursor y registros `" 0 1 2 - a b c`. Cada corrida agrega una línea a `evals/results.jsonl`. Un caso en el que nvim no entrega resultado limpio se cuenta como `sin_oraculo` y no entra en la tasa.
- Al agregar una tecla: añadirla al generador, correr el eval con varias semillas y regenerar el corpus.
