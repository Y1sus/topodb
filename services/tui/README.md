<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Servicio tui: interfaz Textual de tdb (árbol, editor, resultados, ejecución guardada). -->
# tui

Paquete `tdb_tui` (`src/tdb_tui/`). Interfaz Textual de Fase 3: árbol lateral, pestañas de editor SQL, panel de resultados paginado, barra de estado y paleta de comandos.

La tui **solo habla con la capa de sesión** (`tdb_session.api`: `Session`, `RunPlan`, eventos). Depende de `tdb_contracts`, `tdb_config`, `tdb_session`, `tdb_history`, `tdb_export`, `tdb_schemadiff` y `tdb_completion`. Nunca importa `tdb_driver`, `tdb_guard`, `tdb_sqlparse`, `tdb_tunnel` ni `tdb_secrets` (lo verifica `tests/test_tui_structure.py` con `ast`) y jamás ejecuta SQL sin pasar por `session.plan()` y `session.run()`.

## Uso

```sh
./services/tui/run.sh                                    # desde cualquier directorio
PYTHONPATH=services/tui/src uv run python -m tdb_tui     # equivalente, desde la raíz del repo
./services/tui/run.sh --config-dir ./mi-config --export-dir ~/exports
```

Usa `~/.config/tdb` (o `$TDB_CONFIG_DIR`, o `$XDG_CONFIG_HOME/tdb`) si no pasas `--config-dir`. Instalado (`uv tool install .`) el comando es `tdb`; desde el repo, `run.sh` añade `services/tui/src` al `PYTHONPATH`. Exportaciones: `~/tdb-exports` por defecto (0600, nunca sobrescribe: añade `-1`, `-2`).

### Ejemplo mínimo de configuración

`~/.config/tdb/connections.toml`:

```toml
schema_version = 3

[[environments]]
name = "local"
color = "#00aa00"
policy = "open"

[[environments]]
name = "production"
color = "#ff0000"
policy = "strict"

[[connections]]
id = "prod-my"
name = "Prod MySQL"
folder = "Production/Clientes"
engine = "mysql"
host = "10.0.0.5"
port = 3306
user = "app"
database = "ventas"
environment = "production"
secret_ref = "tdb/prod-my"      # la contraseña vive en el keyring

[connections.tunnel]
kind = "ssh"

[connections.tunnel.ssh]
host = "bastion.example.com"
```

`~/.config/tdb/policies.toml`:

```toml
schema_version = 3

[policies.open]
delete_without_where = "confirm"

[policies.strict]
read_only = true
delete_without_where = "block"
drop = "confirm_typing_name"
```

Si el archivo es inválido, el panel lateral muestra archivo, línea, campo y mensaje (sin traceback) y una notificación de error. Corrige y usa `ctrl+p` > "Recargar configuración". Sin conexiones aparece un estado vacío con instrucciones. Una conexión cuyo ambiente o política no existe no se abre (notificación de error).

## Atajos

Definidos como tabla en `src/tdb_tui/keymap.py` (`KEYMAP`: acción -> teclas por defecto). Se pueden cambiar con `keymap.toml` (ver abajo).

| Acción | Teclas |
|---|---|
| Ejecutar selección, o la sentencia bajo el cursor | `ctrl+enter`, `f5`, `ctrl+e`, `super+enter` (cmd+enter) |
| Ejecutar todo el script | `f6` |
| Cancelar ejecución en curso | `esc` |
| Nueva / cerrar pestaña | `ctrl+n` / `ctrl+w` |
| Barra lateral | `ctrl+b` |
| Reconectar | `ctrl+r` |
| Página siguiente de resultados | `f8` |
| Exportar CSV / JSON (lo cargado) | `f2` / `f3` |
| Exportar todo el resultado (csv, json, ndjson) | `ctrl+shift+e` |
| Historial | `f9` |
| EXPLAIN / EXPLAIN ANALYZE (ejecuta) | `f7` / `shift+f7` |
| Comparar esquemas | `ctrl+shift+d` |
| Autocompletar | `ctrl+space` |
| Olvidar contraseña guardada | `ctrl+shift+f` |
| Elegir base de datos (desplegable) | `f4` (o clic en la base de la barra sobre el editor) |
| Copiar celda / fila, ordenar columna (con foco en resultados) | `c` / `C` / `o` (o clic en el encabezado) |
| Mostrar u ocultar el panel de datos de tabla | `ctrl+shift+b`, `alt+d` |
| Panel de datos (con foco en la cuadrícula): recargar, página anterior, siguiente | `alt+r`, `alt+left`, `alt+right` |
| Paleta de comandos | `ctrl+p` |
| Ayuda de atajos | `f1` |
| Salir (cierra sesiones, confirma si hay transacción o ejecución) | `ctrl+q` |

Árbol: `Enter` o doble clic abren la sesión de una conexión o los datos de una tabla o vista (un clic solo mueve el cursor). Clic derecho abre el menú contextual del editor, de los resultados, del árbol o del panel de datos.

### Barra de contexto, pestañas y foco

- Sobre el editor hay una barra con la conexión, el ambiente (con su color de `connections.toml`), la base activa como selector `base ▾`, la etiqueta `Tx: Auto` (solo etiqueta por ahora) y, si la política es `read_only`, el indicador `read_only`. Sigue a la pestaña activa y se actualiza con el evento `DatabaseChanged` y al reconectar. En MongoDB la etiqueta también dice base.
- La base se cambia con clic en la barra o `f4`: un desplegable lista `session.list_databases()` (en un worker; la activa va marcada con `●`; flechas, Enter, o una letra para saltar) y aplica `session.use_database()` con notificación de éxito o error.
- Las pestañas se llaman `Consulta N [conexión]` y se pintan, en negrita y subrayadas, con el color del ambiente (verde en develop, rojo en production, según el color configurado).
- Al conectar (por Enter, menú, contraseña o API) y al abrir una consola el foco queda en el editor.
- Autocompletado en PostgreSQL: el catálogo ofrece como «bases» los esquemas de la base activa (`list_schemas`); al escribir `esquema.` se piden sus tablas y vistas (`list_tables`/`list_views`) y las columnas con `describe(tabla, esquema)`. Las tablas sin calificar son las del esquema actual. MySQL, MariaDB y MongoDB siguen usando `list_databases`.
- El popup de autocompletado se cierra al abrir cualquier modal y no se muestra mientras haya uno abierto.

### Menús contextuales

Clic derecho en el editor, los resultados o el árbol. Se eligen con clic (botón abajo y arriba sobre la misma fila), flechas, `Home`/`End`, `Enter`, `Esc` (cierra el submenú o el menú), `→` y `←` para el submenú, o la letra subrayada. Un clic fuera cierra. El menú se coloca junto al puntero y se voltea o desplaza para no salirse de la pantalla (probado de 60x20 a 200x60). Un nivel de submenú, que se abre al pasar el ratón, con `Enter` o `→`. Los ítems no aplicables aparecen atenuados y no se pueden elegir.

| Zona | Ítems |
|---|---|
| Editor | Cortar, Copiar, Pegar, Seleccionar todo, Ejecutar, Ejecutar todo, Explain, Explain Analyze, Historial, Exportar (CSV, JSON, todo el resultado) |
| Resultados | Copiar celda, fila, columna, Copiar como (CSV, JSON), Ordenar (ascendente, descendente), Siguiente página, Exportar |
| Árbol: conexión | Conectar, Desconectar, Reconectar, Nueva consola, Recargar, Olvidar contraseña guardada, Copiar nombre |
| Árbol: base | Abrir, Hacer activa, Nueva consola, Recargar, Copiar nombre |
| Árbol: tabla o vista | Abrir datos (`enter`), `SELECT * ... LIMIT 100` en nueva consola, Contar filas, Ver DDL, Copiar (nombre, nombre calificado, SELECT), Exportar datos…, Recargar, Propiedades, y bajo «Peligroso»: Vaciar (TRUNCATE) y Eliminar (DROP TABLE o DROP VIEW) |
| Árbol: columna, grupo | Copiar nombre; Recargar (grupo) |
| Panel de datos (celdas) | Copiar celda, fila, columna, Recargar, Página anterior y siguiente, Exportar…, Cerrar pestaña |

Desconectar cierra la sesión (pide confirmación con una transacción abierta y se niega con una ejecución o exportación en curso). Recargar vuelve a listar las bases o tablas del nodo e invalida el autocompletado.

Paleta (`ctrl+p`): ejecutar, ejecutar todo, cancelar, política al fallar (parar, continuar, rollback; se ve en la barra de estado), nueva y cerrar pestaña, recargar configuración, reconectar, exportar CSV y JSON, barra lateral, cambiar de base, begin, commit, rollback y ayuda.

### Atajos personalizables (`keymap.toml`)

Archivo opcional `~/.config/tdb/keymap.toml` (mismo directorio de config). Solo escribe las acciones que quieras cambiar; las teclas de una acción sobrescrita **reemplazan** las de fábrica (las demás acciones no cambian).

```toml
schema_version = 3

[keys]
execute = ["ctrl+enter", "f5"]   # deja de responder ctrl+e y super+enter
execute_all = ["f10"]            # f6 queda libre (f7 es EXPLAIN)
next_page = ["pagedown"]
```

Acciones disponibles (clave -> acción): `execute`, `execute_all`, `cancel_run`, `new_tab`, `close_tab`, `toggle_sidebar`, `reconnect`, `next_page`, `export_csv`, `export_json`, `export_all`, `history`, `explain`, `explain_analyze`, `schema_diff`, `complete`, `forget_password`, `pick_database`, `help`, `quit`, `toggle_data_panel`, `data_reload`, `data_prev_page`, `data_next_page`, `copy_cell`, `copy_row`, `sort_column`.

Reglas:

- Cada tecla debe ser un nombre real de Textual: modificadores `alt`, `ctrl`, `hyper`, `meta`, `shift`, `super` (cmd se escribe `super`) más una tecla (`enter`, `f1`..`f24`, `escape`, `tab`, `space`, `up`, `pagedown`, una letra o un símbolo). El orden de los modificadores no importa (`shift+ctrl+f5` equivale a `ctrl+shift+f5`). `uvx --from textual-dev textual keys` muestra lo que envía tu terminal.
- Una tecla no puede quedar asignada a dos acciones, ni siquiera a una acción que conserva su tecla de fábrica. Para mover una tecla de fábrica a otra acción, reasigna también la acción que la tenía.
- Las letras se leen en minúscula (`C` y `c` son lo mismo para el archivo), así que no se puede reasignar `C` tal cual; `shift+letra` se rechaza porque la terminal envía la mayúscula (usa `ctrl+shift+letra`).
- Evita teclas sin modificador en acciones globales: `priority` las captura incluso con el cursor en el editor.
- Ante cualquier error (sintaxis, acción desconocida, tecla inexistente en Textual, conflicto, archivo ilegible) la tui arranca con los atajos de fábrica, muestra una notificación de error con archivo, línea y campo, y repite el error en la ayuda (`f1`). Nunca hay traceback.
- La barra inferior y la ayuda (`f1`, paleta) muestran las teclas efectivas.
- `ctrl+p` > "Recargar configuración" relee `keymap.toml` y aplica los atajos en caliente con `App.set_keymap` (no requiere reiniciar); si el archivo ahora es inválido vuelve a los de fábrica.

### Tema y diseño (`theme.toml`, «Cambiar tema»)

Por defecto la tui usa `catppuccin-mocha`. Los cuatro sabores (`catppuccin-mocha`, `catppuccin-macchiato`, `catppuccin-frappe`, `catppuccin-latte`) y cualquier tema registrado en Textual son válidos. Archivo opcional `~/.config/tdb/theme.toml` (mismo directorio de config):

```toml
theme = "catppuccin-latte"   # nombre de un tema registrado
icons = "unicode"            # "unicode" (por defecto) o "ascii", sin exigir Nerd Font
```

- `TDB_ICONS=ascii` (o `unicode`) manda sobre `icons` del archivo.
- Archivo inválido (TOML roto, clave desconocida, tema inexistente, `icons` incorrecto): la tui arranca con `catppuccin-mocha` e iconos unicode, notifica `theme.toml:LÍNEA: campo: mensaje` y nunca muestra traceback. `ctrl+p` > «Recargar configuración» también relee el tema.
- `ctrl+p` > «Cambiar tema» abre un selector con vista previa en vivo: al moverte con las flechas el tema se aplica al instante, `Esc` restaura el original y `Enter` lo confirma. Al confirmar se guarda en `theme.toml` cambiando solo la línea `theme` (o agregándola) con escritura atómica y permisos 0600. Si el archivo existe pero es inválido no se toca: el tema vale solo esa sesión y se avisa con una notificación.
- Todo color del CSS sale de variables del tema (`$surface`, `$panel`, `$primary`, `$error`...) y de variables derivadas `$tdb-*` (`tdb-muted`, `tdb-ok`, `tdb-warn`, `tdb-orange`, `tdb-bad`, `tdb-info`, `tdb-on-primary`, `tdb-on-danger`) que `theme.py` calcula por tema con `ensure_contrast`: el texto cumple WCAG 4.5:1 sobre fondo y superficie (también en latte). Los únicos hex literales del paquete viven en `theme.py`; `tests/test_tui_theme.py` falla si aparece otro en un CSS o en un estilo de Rich.
- El color de cada ambiente (`environments.color`) pasa por la misma función para el texto (pestañas, árbol, barra de estado, borde del editor) y para las insignias (fondo + texto legible). Un ambiente sin color propio (el gris neutro) toma verde, amarillo o rojo del tema según el nombre (`local`, `dev/staging/qa/test`, `prod`).
- Resaltado del editor: `text_area_theme` registra un `TextAreaTheme` por tema (palabras clave mauve, cadenas green, números peach, comentarios overlay en cursiva, funciones blue, operadores sky; cursor, línea actual, selección y paréntesis coherentes) válido para SQL y JavaScript (MongoDB). Los tonos oficiales se respetan; solo se aclaran u oscurecen cuando no alcanzan 4.5:1 sobre el fondo del editor (pasa en latte y en parte de frappe).
- Modales: tarjeta con borde `round`, título con icono en la primera línea, cuerpo con scroll, botones fijos abajo y fondo atenuado. Caben en 60x20 y en 200x60. El motivo del guardia lleva el color de su severidad: `allow` verde, `confirm` amarillo, `confirm_typing_name` naranja, `block` rojo; el SQL va en un bloque con palabras clave resaltadas. «Ejecutar» es primario, y de peligro (rojo) en producción o cuando exige teclear el nombre.
- Botones planos de una línea (`ui.ActionButton`): `Ejecutar ⏎`, `Cancelar esc` (tecla atenuada), foco en vídeo inverso, subrayado al pasar el ratón y deshabilitado en cursiva atenuada.
- Los nulos del resultado se muestran como `<null>` atenuado.

## Fase 7.3: paneles, árbol de esquema y datos de tabla

### Paneles redimensionables

Hay tres divisores: barra lateral | zona central, editor | resultados y editor | panel de datos. Se arrastran con el ratón (botón abajo, mover, soltar; funciona bajo tmux con `mouse on`), y con foco (clic o `tab`) responden a flechas (1 celda), `shift`+flechas (8 celdas) y `Home` (restaura ese divisor). El divisor se pinta con un agarre en el centro, cambia de color al pasar el ratón o al enfocarlo y pide el cursor `ew-resize` o `ns-resize` a las terminales que lo soportan. «Restablecer diseño» (paleta) vuelve a los valores de fábrica.

- Mínimos: barra lateral 16 columnas, zona central 30, editor+resultados 24, panel de datos 30, editor 6 filas, resultados 5. Si la pantalla es más chica que la suma de los mínimos (p. ej. 60x20 con el panel abierto) el espacio se reparte a partes proporcionales y ningún panel llega a 0. El tamaño se vuelve a acotar al redimensionar la terminal sin perder la preferencia guardada.
- Persistencia: `layout.toml` en el directorio de estado de la tui (`$XDG_STATE_HOME/tdb`, o `~/.local/state/tdb`; se puede inyectar con `TdbApp(state_dir=...)`). Claves `sidebar`, `results`, `data` (celdas). Se escribe al soltar el divisor o al restablecer, por reemplazo atómico (0600). Un archivo corrupto (TOML roto, tipo o rango inválido, clave desconocida) se ignora con una advertencia y se usan los tamaños de fábrica; no se sobrescribe hasta que el usuario mueva algo.

### Árbol de esquema

conexión > bases > `tables (N)` y `views (N)` > tabla > `columns`, `keys`, `indexes` (MongoDB: base > colección > `campos`, `índices`; si la base tiene vistas, base > `collections (N)` y `views (N)`). Todo se carga al expandir en un worker con «cargando…» en el nodo; los errores salen como notificación y el nodo vuelve a poder expandirse. Las columnas muestran el tipo atenuado a la derecha y un icono de llave (`PK`) o de referencia (`FK`). La estructura de cada tabla (`session.table_info`) queda en caché y «Recargar» invalida solo la rama pedida (conexión, base, tabla o grupo).

- PostgreSQL añade el nivel de esquema: conexión > bases > esquemas (`session.list_schemas`) > `tables (N)` / `views (N)` > tabla. La base activa lleva `●` y las demás `○`: no se expanden (la conexión solo ve una base); su menú ofrece «Hacer activa» (`use_database`) y, al llegar `DatabaseChanged` (menú, `f4` o editor), el árbol se rehace y se cierran las pestañas de datos de esa conexión. En PostgreSQL el `database=` de `list_tables`, `list_views`, `table_info`, `select_table_sql`, etc. es el ESQUEMA del nodo (nunca el nombre de la base). MySQL, MariaDB y MongoDB no tienen ese nivel.
- Las cargas pasan por `LoadQueue` (`load_queue.py`): una a la vez por conexión (la sesión rechaza lo concurrente con `SessionBusy`). Un `SessionBusy` no es un fallo: se reintenta tras 150 ms (hasta 40 veces) y solo después se avisa.
- Filtro incremental: `/` o `ctrl+f` con el foco en el árbol abre el campo; filtra por subcadena (sin distinguir mayúsculas) los hijos de `tables`, `views` y las colecciones y muestra `tables (1/12)`. `Esc` limpia y devuelve el foco. No toca conexiones ni bases.
- `Right` expande y `Left` contrae o sube al padre.

### Panel de datos de tabla

`Enter` o doble clic sobre una tabla o vista abre una pestaña a la derecha del editor (título `base.tabla [conexión]` en el color del ambiente; si ya estaba abierta se reutiliza). Barra con `WHERE` y `ORDER BY` (`Enter` aplica; se acepta la palabra clave opcional), botones `Recargar`, `◂ Ant.`, `Sig. ▸`, tamaño de página (cicla 100/200/500/1000), `Copiar celda`, `Copiar fila` y `Exportar…` (modal de «Exportar todo» con el SELECT completo y los filtros), y una línea de estado (`filas 201-400 | pág 2 | 200 por página`). Cierra con `ctrl+w` (con el foco en el panel), con la `×` de la pestaña o desde el menú de celdas; `ctrl+shift+b`/`alt+d` lo oculta o muestra. Es de solo lectura; cada `TableTab` (`data_model.py`) conserva tabla, base, `TableSchema` (con la clave primaria), página y filtros para editar en la Fase 7.4.

- Todo SQL sale de la sesión (`select_table_sql`, `count_rows_sql`, `table_ddl`, y los de vaciar/eliminar) y se ejecuta con `plan()` + `run()` como el editor, con el mismo guardia y las mismas confirmaciones. Los datos de tabla no pasan por el panel de resultados ni por el log de mensajes del editor: `RunState.sink` desvía el cursor al panel de datos. Comparten el candado de «una ejecución a la vez».
- Los filtros son texto del usuario concatenado por la sesión: antes de confirmar o ejecutar, la tui exige que el plan sea una sola sentencia y (en SQL) un `SELECT`; si no, rechaza sin ejecutar.
- Paginación: se pide `LIMIT tamaño+1 OFFSET página*tamaño`; la fila de más solo marca «hay otra página». Una página fallida deja la anterior.
- «Exportar datos…» pide `select_table_sql(limit=None, offset=0)`: todo el contenido, sin tope ni aviso. Si la sesión rechaza el SELECT, se avisa y no se abre el modal.
- Cuando el usuario declina o el guardia bloquea una carga lateral (datos, conteo, vaciar, eliminar) sale un solo aviso (`RunSink.reported`): el de la cancelación o el bloqueo, no además un «No se pudo…».
- «Contar filas» ejecuta `count_rows_sql` y notifica el número (y lo muestra en el estado si la tabla está abierta). «Ver DDL» abre un modal de solo lectura con resaltado SQL y «Copiar». «Propiedades» lista columnas, clave primaria, índices y claves foráneas.
- Vaciar y Eliminar piden primero un modal propio («Se eliminarán todas las filas de db.tabla. Esta acción no se puede deshacer»; botón de peligro rojo, foco en Cancelar) y luego pasan por el guardia, que puede pedir otra confirmación o bloquear (se muestra su modal y no se ejecuta). En MongoDB el modal dice «documentos» y Vaciar es `deleteMany({})` (el guardia lo trata como `delete_without_where`). Vaciar no aparece en vistas (Eliminar vista usa `drop_view_sql`). Tras eliminar se recarga la rama del árbol (base o esquema) y se cierran las pestañas de esa tabla; tras vaciar, la pestaña abierta recarga su primera página. Solo se habilitan si la sesión ofrece `truncate_table_sql` y `drop_table_sql` (`drop_view_sql` para vistas); si no, aparecen atenuadas con el aviso «pendiente de API de citado». La tui nunca cita identificadores.

## Qué se ejecuta y cómo va (P2, P2b, P2c)

- **Resalte de la sentencia.** Con retardo de 150 ms tras mover el cursor o editar, la tui pide `session.statements(...)` (nunca `plan()`, sin historial) con la misma petición que `f5` y pinta con un fondo sutil las líneas de lo que se ejecutaría: la selección si hay, si no la sentencia del cursor. La barra de estado dice «Ejecutará: línea N» o «líneas N-M». Mientras se escribe no hay análisis: el resalte se oculta y reaparece al pausar. Sin sesión, o si `statements` falla, no se pinta nada. Núcleo puro en `marks.py` (`target_of`), colores en `theme.py` (`statement_bg`, `cursor_statement_bg`).
- **Marcas en la línea (como DataGrip).** `SqlEditor.render_line` parte de la línea cacheada de Textual y le añade, sin cambiar su ancho, la marca en la primera celda del margen del número de línea y, tras el texto, el tiempo atenuado (`415 ms`, `3 s`, `1:07`). Estados: spinner (ejecutando, tiempo en vivo), ● en cola, ⚠ esperando confirmación o 0 filas afectadas en `UPDATE`/`DELETE`, ✓ correcta, ✗ error (con el mensaje al final de la línea), ⊘ cancelada o confirmación declinada, 🛡 bloqueada por el guard (con la regla). Con ASCII (`TDB_ICONS=ascii` o `theme.toml`): `v x ! - #` y spinner `|/-\`. Un script con varias sentencias muestra el estado de cada una. Pasar el ratón por el margen muestra el detalle (tooltip).
- **Vida de una marca.** Se conserva mientras no cambie el texto de esa sentencia: al editar se compara por prefijo y sufijo comunes, las marcas posteriores se desplazan y la que se toca se borra (huella del texto + rango). Cambiar la base activa, reconectar o desconectar borra las ya terminadas. EXPLAIN y las cargas laterales (datos de tabla, conteo) no dejan marcas.
- **Guard en tiempo de ejecución.** Al ejecutar, si `plan()` exige confirmación la sentencia queda en ⚠ «esperando confirmación» mientras el modal está abierto; confirmar pasa a spinner y luego ✓/✗; declinar deja ⊘ y no llama a `run`; un bloqueo deja 🛡 y tampoco. Gancho para el contrato v7: `marks.attention_of` ya lee `report.warnings` si existe (advertencias del servidor y `affected_rows` quedan para entonces).
- **Barra de actividad.** Al inicio de la barra de estado: spinner, conexión/base, sentencia abreviada, tiempo `m:ss` en vivo y `esc cancela`; con varias tareas (consulta, exportación con filas y filas/s, carga de datos de tabla, carga del árbol, conexión) «N en curso». Tras 3 s pasa al color de advertencia y dice «esc para cancelar». Además: spinner en la pestaña del editor que ejecuta y en la pestaña de datos que carga, y «Ejecutando… 0:07» en la línea de información de resultados hasta la primera página. Todo sale de `TdbApp.activities()` (estado de la app, sin registro paralelo) y lo anima un temporizador de Textual de 100 ms (`exec_feedback.py`) que solo corre mientras haya algo que animar, refresca solo las líneas con spinner (`refresh_lines`) y nunca cambia una altura. El rótulo de la pestaña se actualiza sin `Tab.Relabelled` (reanimaría el subrayado en cada cuadro).
- **Avisos.** «Ejecutando…», «Ejecución completada…», «N filas cargadas» y «N filas de tabla» ya no son emergentes (`notify(..., routine=True)`), pero siguen en `notifications_log` y en «Mensajes». Máximo 3 avisos visibles (se retira el más antiguo que no sea error), repetidos en menos de 1 s se fusionan (`×3`), duran 2,5 s (info), 6 s (advertencia) y 10 s (error); los errores y bloqueos nunca se fusionan. Política pura en `toasts.py`. El centro de notificaciones queda para después.

## Ejecución segura

`plan(...)` -> si está vacío: "nada que ejecutar"; si está bloqueado: modal con las razones del guardia y no se llama a `run`; si requiere confirmación: modal con sentencias y riesgos (con `confirm_text` hay que teclear el texto exacto: el botón sigue deshabilitado mientras no coincida, sin `strip` ni cambio de mayúsculas); si es válido: `run(plan, Confirmation(plan_id, typed), on_failure=...)`. La lógica vive en `flow.py` y falla cerrado (decisión inconsistente = bloqueo). `PlanRejected` y `SessionBusy` salen como notificaciones de error.

El resultado llega por eventos desde hilos (`post_message`), la UI sigue respondiendo (progreso `i/total` y log "Mensajes" por sentencia, refrescados a 10 Hz). La tabla muestra la última sentencia con resultado; el resto de cursores se cierran.

Toda acción asíncrona (conectar, ejecutar, cancelar, paginar, exportar, copiar, reconectar, cargar metadatos) notifica éxito o error con `notify`; el historial queda en `app.notifications_log`.

## Fase 5

Todo lo que ejecuta o exporta pasa por `session.plan()` y, tras la confirmación exacta del guardia, por `session.run()` o `session.export()`. Un plan bloqueado no llega nunca a `run` ni a `export`.

### Historial (`f9`, paleta «Historial»)

Al arrancar se abre `HistoryStore(default_path())` y se pasa `recorder=store.record` a la fábrica de sesión. Si no se puede abrir, la tui avisa y sigue sin historial. La pantalla tiene búsqueda de texto completo (FTS), filtros por conexión, ambiente y resultado, tabla paginada, detalle con la sentencia completa y los botones «Insertar en el editor» (también `Enter` en la fila), «Copiar sentencia» y «Limpiar historial» (con confirmación). Bloqueados, declinados, cancelados y fallidos tienen etiqueta y color propios. Insertar solo escribe en el editor: nunca ejecuta. Una sentencia con secretos redactados (`'***'`) avisa. Cancelar el modal de confirmación llama `session.record_declined(plan)`. `HistoryFailed` sale como advertencia (una vez por motivo). Las búsquedas corren en un worker.

### EXPLAIN (`f7`) y EXPLAIN ANALYZE (`shift+f7`)

Sobre la selección (una sola sentencia) o la sentencia bajo el cursor, solo SELECT, INSERT, UPDATE y DELETE (otra cosa: «EXPLAIN no aplica»). Texto enviado: MySQL `EXPLAIN` / `EXPLAIN ANALYZE`, MariaDB `EXPLAIN` / `ANALYZE`, PostgreSQL `EXPLAIN` / `EXPLAIN (ANALYZE, BUFFERS)`. ANALYZE avisa que EJECUTA la sentencia y luego sigue el flujo normal: el guardia clasifica la sentencia interna, así que un DELETE pide confirmación o se bloquea. El resultado va al panel de resultados.


### MongoDB

- **EXPLAIN**: `f7` envuelve la sentencia como `db.col.find(...).explain("queryPlanner")` y `shift+f7` como `explain("executionStats")` (avisa que ejecuta la lectura). Solo `find` y `aggregate` de lectura (sin `$out` ni `$merge`); las escrituras, `findOne`, `show ...` y lo demás se rechazan con «EXPLAIN no aplica» sin ejecutar nada. Nunca se antepone `EXPLAIN`. La sentencia se elige con `session.plan` (mongoparse: se separa por `;` o salto de línea a profundidad 0), se le quitan comentarios y `;` de los bordes y `.toArray()`/`.pretty()` finales, y el texto envuelto se vuelve a analizar: si no es una sola lectura sin riesgos, no se ejecuta (falla cerrado). Límite: el análisis de la selección o el cursor pasa por el historial como cualquier plan (una escritura bloqueada por la política deja su entrada BLOCKED).
- **Comparar esquemas** (`ctrl+shift+d`): «Comparar esquemas no aplica a MongoDB». Con el editor activo en MongoDB no se abre la pantalla ni se leen snapshots; el selector solo ofrece conexiones SQL y una elección con MongoDB (sola o mezclada) se rechaza.
- **Textos**: el árbol dice «colecciones» y «campos»; el menú contextual crea `db.getCollection("x").find({}).limit(100)` (con `getSiblingDB` si hay base); el editor resalta JavaScript en conexiones MongoDB y SQL en el resto.
- **Exportar** (`f2`, `f3`, todo): igual que en SQL; los documentos llegan aplanados (`address.city`) y salen como columnas.
- Autocompletado: solo cableado; `list_tables` del catálogo lista colecciones y el motor de sugerencias es `tdb_completion`.
### Exportar todo el resultado (`ctrl+shift+e`, paleta o menú de resultados)

Re-ejecuta la sentencia que produjo el resultado actual (queda guardada al mostrar el resultado) por plan, confirmación y `session.export`. El modal pide formato (csv, json, ndjson) y ruta (por defecto `<export-dir>/<conexión>-<fecha>.<ext>`); si el archivo existe pide confirmar la sobrescritura. La barra de estado muestra «exportando N filas», `Esc` cancela y `ExportFinished` notifica ruta, filas y tamaño o el error. «Exportar lo cargado» (`f2`/`f3`) usa `tdb_export.export_pages` (mismo formato; booleanos `true`/`false`, binarios `0x...`) con `formula_guard` en CSV (las celdas de texto que empiezan con `=`, `+`, `-`, `@` llevan `'` delante) y nunca sobrescribe (añade `-1`, `-2`).

### Comparar esquemas (paleta «Comparar esquemas…», `ctrl+shift+d`)

Elige dos conexiones abiertas del mismo motor (y base o esquema opcional por lado; la misma conexión con dos bases sirve). Los `schema_snapshot()` se piden en workers y `tdb_schemadiff` produce el informe con resumen, desplazable, con copiar y exportar a `esquema-<fecha>.txt`. Motores distintos: aviso de error. Sin diferencias: «Sin diferencias». Solo lectura, nunca genera DDL.

### Autocompletado (`ctrl+space`)

Ventana junto al cursor, automática tras `.` o tras 2 caracteres con una pausa de 150 ms. Flechas navegan, `Tab`/`Enter` aceptan (reemplazan desde `replace_start`), `Esc` cierra, escribir sigue filtrando. Cerrada, `Enter` y `Tab` son del editor. `SessionCatalog` guarda en caché bases, tablas y columnas por conexión: consultar nunca espera, lo que falta se carga en un worker y al llegar se refrescan las sugerencias abiertas. La caché se invalida al cambiar de base, reconectar o recargar la configuración. Sin sesión solo hay palabras clave. Una carga fallida avisa una vez; una carga correcta se ve porque aparece la ventana.

Las sugerencias de tablas incluyen las vistas: `SessionCatalog.tables()` suma `list_views` a `list_tables` en la misma carga serializada (MongoDB no tiene vistas SQL).

Límites (los de `tdb_completion`): los esquemas de PostgreSQL (`public.tabla`) no están modelados y las subconsultas y CTE son mejor esfuerzo.

### Contraseña guardada que rota

«Olvidar contraseña guardada» (paleta, `ctrl+shift+f`) pide confirmación y llama `tdb_session.forget_password(connection)` en un worker; avisa si había algo guardado o no. `StoredPasswordRejected` avisa «La contraseña guardada fue rechazada: escribe la nueva» (el modal de contraseña lo abre la sesión).

### Límites de la Fase 5

- El historial usa `f9` y no `ctrl+h`, que en muchas terminales es Backspace (`^H`).
- `ctrl+space` llega como `ctrl+@` en muchas terminales (ambas son teclas por defecto). `ctrl+shift+letra` exige protocolo de teclado extendido (kitty sí); si no llega, usa la paleta.
- EXPLAIN elige la sentencia con un cortador léxico propio (cadenas, comentarios, `$$`); quien clasifica y ejecuta es siempre la sesión.
- Solo una ejecución o exportación a la vez por la app.

## Terminal: kitty + tmux

`ctrl+enter` y `cmd+enter` dependen de la terminal. `f5` y `ctrl+e` funcionan en cualquier terminal. Para comprobar qué envía tu terminal (`textual` CLI viene en `textual-dev`, no en `textual`):

```sh
uvx --from textual-dev textual keys
```

Si al pulsar `ctrl+enter` aparece `enter` sin `ctrl`, la terminal no lo distingue: usa `f5` o `ctrl+e`.

Configuración sugerida:

```conf
# ~/.config/kitty/kitty.conf   (kitty ya envía teclas extendidas con el protocolo de teclado)
# map cmd+enter send_text all \x1b[13;9u     # solo si quieres cmd+enter como super+enter

# ~/.tmux.conf
set -g mouse on                 # clic derecho y selección con el ratón
set -s extended-keys on         # deja pasar ctrl+enter y otras teclas
set -as terminal-features 'xterm*:extkeys'
set -g set-clipboard external   # el portapapeles lo escribe tmux, no la app
```

Portapapeles: si existe la variable `TMUX`, `clipboard.py` ejecuta `tmux load-buffer -w -` (sin shell, texto por stdin, timeout 2 s, en un worker) porque el OSC 52 de la app no llega a través de tmux con `set-clipboard external`. Fuera de tmux usa OSC 52 (`App.copy_to_clipboard`). Si tmux falla, cae a OSC 52 y avisa. "Pegar" del menú usa el portapapeles de la app; el pegado del terminal (bracketed paste) lo maneja el `TextArea`.

## Arquitectura

```
tdb_tui/
  app.py        TdbApp: layout, workers de hilo, eventos de sesión, menú, paleta
  flow.py       núcleo puro plan -> guardia -> confirmación -> run (falla cerrado)
  widgets.py    ConnectionTree, SqlEditor, ResultsPanel, StatusBar
  screens.py    modales: contraseña, confirmación, bloqueo, elección, ayuda
  menu.py       MenuItem, constructores de menús, colocación en pantalla y ContextMenu (modal)
  context_bar.py barra de contexto sobre el editor (conexión, ambiente, base, Tx, read_only)
  keymap.py     tabla de atajos, lectura y validación de keymap.toml
  clipboard.py  tmux load-buffer / OSC 52
  files.py      rutas únicas y escritura atómica de texto (0600)
  explain.py    sentencia bajo el cursor y texto EXPLAIN por motor (MongoDB: envoltura `.explain()`)
  history_screen.py  pantalla de historial
  export_screen.py   modal de exportar todo el resultado
  diff_screen.py     selección de conexiones e informe de esquema
  autocomplete.py    SessionCatalog (caché), ventana y controlador de teclas
  model.py      helpers puros (colores de ambiente, formato, orden, SQL de ayuda)
  theme.py      paleta Catppuccin, contraste WCAG, ambiente, resaltado, iconos, theme.toml
  styles.py     hoja de estilos global (solo variables del tema)
  ui.py         ActionButton, título con icono, SQL resaltado, casillas
  theme_screen.py selector de tema con vista previa
  layout.py     divisores arrastrables, mínimos y layout.toml (estado)
  schema_tree.py árbol de esquema, grupos, filtro y caché de estructura
  load_queue.py cola de cargas de metadatos (una a la vez, reintenta SessionBusy)
  data_model.py modelo puro de la pestaña de datos (página, filtros, textos)
  data_panel.py panel de datos: pestañas, filtros, botones y cuadrícula
  table_actions.py mixin de la app: árbol perezoso, datos, contar, DDL, peligro
  table_screens.py modales de DDL y propiedades
```

`session_factory` es inyectable (`TdbApp(session_factory=...)`); por defecto importa `tdb_session.open_session` de forma perezosa y, si no existe, notifica el error. Se invoca como `factory(connection, environment, policy, secrets=..., password_prompt=..., on_event=...)`. La contraseña se pide en un modal desde el hilo del worker, no se guarda ni se loguea. El modal incluye la casilla «Recordar en el llavero» (desmarcada por defecto) y el prompt devuelve `PasswordAnswer(value, remember)`; la sesión guarda en el llavero y avisa con `SecretSaved` (notificación «Contraseña guardada en el llavero») o `SecretNotSaved` (advertencia con el motivo; la sesión sigue abierta).

Producción visible: con `Policy.read_only` o ambiente de nombre/color de producción, la barra de estado y el borde del editor toman el color del ambiente y se muestra "SOLO LECTURA" si la política es de solo lectura.

## Pruebas y evals

- Puerta: `uv run pytest services/tui -q` (Pilot headless con `FakeSession` de `tests/fake_session.py`, sin red; cada prueba < 2 s). `tests/conftest.py` permite sockets unix (self-pipe de asyncio) y mantiene TCP bloqueado.
- Eval: `uv run python services/tui/evals/run_evals.py`. (a) 600 escenarios aleatorios de flujo (semilla fija: alcance x decisión del guardia x entrada de confirmación correcta, vacía, con espacio, mayúsculas, salto de línea o cancelada) donde `run` solo se invoca cuando corresponde y con la confirmación exacta, más 12 por la UI real con Pilot; (b) receptividad con 2000 sentencias en ráfaga: la espera del bucle de eventos y la latencia de tecla deben ser < 250 ms; (c) cada acción asíncrona produce al menos una notificación (incluidas guardado en llavero y keymap); (d) 240 keymaps aleatorios (válidos, con tecla movida, con tecla inexistente, en conflicto con un default, en conflicto entre sobrescritas y con error del cargador): o se aplican exactamente o se cae a defaults con una notificación de error, y la tecla nueva ejecuta mientras la antigua deja de hacerlo; (e) 48 respuestas de contraseña con la casilla marcada y desmarcada, guardado correcto y fallido, donde el valor no aparece en notificaciones, logs, pantalla, ayuda ni estado. Umbral 100 %. Cada corrida agrega una línea a `evals/results.jsonl` (ignorado por git).
- Fase 5: 320 escenarios aleatorios (semilla fija, 80 trozos) de EXPLAIN, EXPLAIN ANALYZE, exportar todo e insertar del historial x decisión del guardia (permitir, confirmar, teclear, bloquear) x entrada del usuario: sin plan y confirmación exacta no se ejecuta ni se exporta, un bloqueado nunca llega a `run`/`export`, insertar no planifica ni ejecuta, y cada caso notifica. Más 22 casos de notificación nuevos en el eval de notificaciones y la prueba (`timing`) de que el autocompletado con un catálogo de 0.5 s no bloquea el bucle más de 50 ms.
- MongoDB: `tests/test_tui_mongo.py` (52 casos: envoltura de EXPLAIN, rechazo de escrituras y `$out`/`$merge`, diff, editor, árbol, exportar documentos aplanados) y en el eval 240 casos sembrados de EXPLAIN (solo lecturas, siempre envueltas, nunca `EXPLAIN` SQL) más 4 de UI (`f7`, escritura rechazada, diff, resaltado).
- Diseño: `tests/test_tui_theme.py` (contraste de 4 temas por tabla de pares, solo variables del tema, ambiente, `theme.toml`, capturas de resaltado) y `tests/test_tui_design.py` (todo modal cabe en 60x20 y 200x60, foco, Esc, variantes, tema en vivo, ANSI). Eval `tests/test_tui_design_eval.py`: renderiza cada modal y la pantalla principal en los 4 Catppuccin y mide el contraste real de cada celda (umbral 4.5:1, 100 %).
- Fase 7.3: `test_tui_layout.py` (geometría pura 60x20..200x60, ida y vuelta y corrupción de `layout.toml`, arrastre con ratón, teclado, sabotajes), `test_tui_load_queue.py` (nunca dos cargas, `SessionBusy` se reintenta), `test_tui_tree.py` (grupos, perezoso, filtro, rama, sesión estricta), `test_tui_data_panel.py` (una pestaña por tabla, WHERE/ORDER BY, offsets, botones con `pilot.click` real, posiciones estables al enfocar, aislamiento del panel de resultados, guardia), `test_tui_table_menu.py` (todo ítem alcanzable por clic y teclado, DDL, propiedades, peligro) y el eval `test_tui_layout_eval.py` (10 caminatas aleatorias con invariantes). La `FakeSession` ofrece `strict_busy`, `busy_for`, `table_info`, `select_table_sql` y compañía. `test_tui_pg_tree.py` cubre el árbol de PostgreSQL (con sabotaje y propiedad aleatoria), los modales de peligro, los avisos de cancelación y las vistas del autocompletado. Aislamiento: `conftest.py` apunta `HOME`, `XDG_STATE_HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME` y `XDG_CACHE_HOME` a un directorio temporal en CADA prueba (`_home_aislado`) y una fixture de sesión (`real_home_baseline`, `home_guard.py`) compara, solo leyendo, `~/.local/state/tdb`, `~/.local/share/tdb`, `~/.config/tdb` y `~/tdb-exports` antes y después: cualquier cambio falla la sesión (`test_tui_isolation.py`). Antes, `test_tui_design.py` construía `TdbApp` sin `history_store` y creaba `~/.local/share/tdb/history.sqlite` en el home real.
- P2/P2b/P2c: `tests/test_tui_marks.py` (núcleo puro: tiempos, ajuste por edición con propiedad aleatoria, estados por sentencia, actividad, política de avisos, iconos de 1 celda y contraste en los 4 temas) y `tests/test_tui_exec_feedback.py` (Pilot: propiedad resaltado = `plan(CURSOR)` con el parser real, retardo y cero `plan()`, spinner y contador en la línea correcta con ejecución sostenida, ✓/✗/⊘/⚠/🛡, script de 3 sentencias, persistencia y borrado al editar, confirmación declinada y bloqueo sin `run`, barra de actividad, tope de 3 avisos, alturas estables, clics reales). La `FakeSession` suma `hold_at` (sostiene una sentencia ya iniciada hasta `release`), `real_parse` (usa `statements_for` real) y `zero_on`. El eval añade comprobaciones puras con 5 sabotajes y 8 escenarios con Pilot (incluido el resalte por el camino real de la app y el tope de avisos) con 8 sabotajes de UI: cada sabotaje debe hacer fallar su comprobación con un `False` limpio (una excepción no cuenta como detectado).
- En la puerta el eval se parte en secciones (`tests/test_tui_evals.py`) para respetar el límite de 2 s por prueba.

## Límites

- Una ejecución a la vez en toda la app; una sesión por conexión.
- «N filas de tabla» (carga de datos) también es rutinario (`routine=True`): extensión deliberada de «N filas cargadas».
- Con una ejecución en curso la barra de estado omite el estado de sesión y `ejecutando i/total` (los dice la barra de actividad) y recorta la actividad antes que el ambiente o SOLO LECTURA (a 80 columnas queda `⠼ 0:07`).
- Marcas: las advertencias del servidor (`warnings`) y `affected_rows` necesitan el contrato v7; hoy ⚠ solo sale por confirmación pendiente o `UPDATE`/`DELETE` con 0 filas. No hay salto entre marcas (`]`/`[`) ni se restauran al reabrir (P3). 🛡 mide 1 celda según Rich; algunas terminales lo dibujan de 2.
- Ordenar, copiar y exportar «lo cargado» operan sobre las filas cargadas (páginas pedidas con `f8`); para todo el resultado usa «Exportar todo».
- El filtro de resultados llega en una fase posterior.
- El panel de datos no ordena por clic en el encabezado (la tui no cita identificadores para armar un `ORDER BY`): escribe el orden en el campo. «Exportar lo cargado» (`f2`/`f3`) sigue operando sobre los resultados del editor.
- La pestaña de datos no se restaura al reiniciar (solo los tamaños).
- Las vistas solo se agrupan si la sesión ofrece `list_views`; sin ella, todo cae en `tables`. Sin `list_schemas` el árbol de PostgreSQL muestra solo `public`.
- PostgreSQL: el autocompletado de tablas sigue pidiendo `list_tables(None)` (esquema `public`); los esquemas no públicos no se sugieren.
- El filtro del árbol solo reconstruye grupos ya cargados; una base sin expandir no tiene nada que filtrar.
- `secrets` se pasa como `None` a la fábrica: la sesión real resuelve el keyring. `recorder` solo se pasa si hay historial.
- Clic derecho bajo tmux exige `set -g mouse on`.
- `ChoiceModal` (sobrescribir, desconectar, salir) conserva el foco inicial en «No»: Enter nunca confirma por accidente, por eso su botón primario no nace enfocado.
- Contraste: se mide en los modales y la pantalla principal; el borde, las guías del árbol y el resto de decoración quedan fuera. El texto atenuado de los botones de color (primario, peligro) usa cursiva en lugar de atenuado.
- `theme.toml` se lee con `tomllib` en la propia tui (`tdb_config` no tiene lector): conviene moverlo a `tdb_config` junto a `keymap.toml`.
