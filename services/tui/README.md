<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Servicio tui: interfaz Textual de topodb (árbol, editor, resultados, ejecución guardada). -->
# tui

Paquete `tdb_tui` (`src/tdb_tui/`). Interfaz Textual de Fase 3: árbol lateral, pestañas de editor SQL, panel de resultados paginado, barra de estado y paleta de comandos.

La tui **solo habla con la capa de sesión** (`tdb_session.api`: `Session`, `RunPlan`, eventos). Depende de `tdb_contracts`, `tdb_config`, `tdb_session`, `tdb_history`, `tdb_export`, `tdb_schemadiff`, `tdb_completion`, `tdb_vimedit` (motor puro del modo vim) y `tdb_importer` (solo para «Importar de DataGrip…»; el importer depende únicamente de contracts y config). Nunca importa `tdb_driver`, `tdb_guard`, `tdb_sqlparse`, `tdb_tunnel` ni `tdb_secrets` (lo verifica `tests/test_tui_structure.py` con `ast`) y jamás ejecuta SQL sin pasar por `session.plan()` y `session.run()`.

## Uso

```sh
./services/tui/run.sh                                    # desde cualquier directorio
PYTHONPATH=services/tui/src uv run python -m tdb_tui     # equivalente, desde la raíz del repo
./services/tui/run.sh --config-dir ./mi-config --export-dir ~/exports
```

Usa `~/.config/tdb` (o `$TDB_CONFIG_DIR`, o `$XDG_CONFIG_HOME/tdb`) si no pasas `--config-dir`. Instalado (`uv tool install .`) el comando es `topodb` (y `topodb-import` para importar por línea de comandos); desde el repo, `run.sh` añade `services/tui/src` al `PYTHONPATH`. Exportaciones: `~/tdb-exports` por defecto (0600, nunca sobrescribe: añade `-1`, `-2`).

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
| Comentar o descomentar la línea o la selección (foco en el editor) | `ctrl+slash`, `ctrl+underscore`, `ctrl+shift+7` |
| Nueva / cerrar pestaña | `ctrl+n` / `ctrl+w` |
| Pestaña anterior / siguiente (editores, o las de datos con el foco en su panel) | `ctrl+alt+left` / `ctrl+alt+right` |
| Centro de notificaciones | `f10` |
| Mostrar u ocultar el árbol (barra lateral) | `ctrl+b` |
| Saltar al panel de la izquierda, abajo, arriba o derecha | `alt+h`, `alt+j`, `alt+k`, `alt+l` |
| Reconectar (con el foco en el editor en modo vim solo `alt+shift+r`: `ctrl+r` es rehacer; bajo tmux llega como `alt+R` y la tui lo lee como `alt+shift+r`) | `ctrl+r`, `alt+shift+r` |
| Alternar editor vim/normal | `alt+v` |
| Página siguiente de resultados | `f8` |
| Exportar CSV / JSON (lo cargado); con el foco en la cuadrícula de datos `f2` edita la celda | `f2` / `f3` |
| Exportar todo el resultado (csv, json, ndjson) | `ctrl+shift+e` |
| Historial | `f9` |
| EXPLAIN / EXPLAIN ANALYZE (ejecuta) | `f7` / `shift+f7` |
| Comparar esquemas | `ctrl+shift+d` |
| Autocompletar | `ctrl+space` |
| Olvidar contraseña guardada | `ctrl+shift+f` |
| Elegir base de datos (desplegable) | `f4` (o clic en la base de la barra sobre el editor) |
| Copiar celda / fila, ordenar columna (con foco en resultados; en modo vim ordenar es `s`) | `c` / `C` / `o` (o clic en el encabezado) |
| Mostrar u ocultar el panel de datos de tabla | `ctrl+shift+b`, `alt+d` |
| Panel de datos (con foco en la cuadrícula): recargar, página anterior, siguiente | `alt+r`, `alt+left`, `alt+right` |
| Cuadrícula editable (con foco en ella): editar celda, enviar cambios, descartarlos | `f2`, `Enter` o doble clic / `ctrl+s` / `ctrl+z` |
| Campo de edición: confirmar, cancelar, poner NULL | `Enter` / `Esc` / `ctrl+0` o `alt+0` |
| Paleta de comandos | `ctrl+p` |
| Ayuda de atajos | `f1` |
| Salir (cierra sesiones, confirma si hay transacción o ejecución) | `ctrl+q` |

Árbol: `Enter` o doble clic abren la sesión de una conexión o los datos de una tabla o vista (un clic solo mueve el cursor). Clic derecho abre el menú contextual del editor, de los resultados, del árbol o del panel de datos.

### Foco visible y saltos entre paneles

Vale en los dos modos. Hay cuatro paneles: árbol, editor (con sus pestañas), resultados/mensajes y datos (filtros, botones y cuadrícula).

- **El enfocado** tiene borde fino de color (`round`) en el acento del tema (`$tdb-info`; en el editor, el color armonizado del ambiente de la conexión) y su cabecera dice `▌ Árbol`, `▌ Editor`, `▌ Resultados` o `▌ Mensajes`, `▌ Datos · filtros` / `· cuadrícula` / `· botones` / `· celda` (`>` en modo ASCII). Los demás llevan borde `round` neutro, título atenuado y, en las cuadrículas, el cursor sin color de acento.
- El borde está siempre reservado: el foco solo cambia trazo y color, nada se mueve ni cambia de tamaño (`panel_focus.py`, `styles.py`).
- `alt+h/j/k/l` salta al panel visible más cercano en esa dirección; si hay dos (desde el árbol, editor o resultados), al último usado. Dentro del panel de datos `alt+k` va al campo `WHERE` y `alt+j` a la cuadrícula. Los paneles ocultos no cuentan. Con el foco en el buscador del árbol `alt+l` sigue siendo «Cargar la base activa». Se pueden cambiar con `focus_left`, `focus_down`, `focus_up` y `focus_right` en `keymap.toml`.
- **Por qué no `ctrl+w` + `h/j/k/l`:** `ctrl+w` ya cierra la pestaña (editor en Normal y panel de datos) y en Insert borra la palabra; convertirlo en prefijo rompería ambas cosas, así que el salto usa `alt`.

### Ocultar el árbol

- Se oculta con el icono `⇤` de la cabecera del árbol (tooltip con la tecla; resalta al pasar el ratón), «⇤ Ocultar árbol» del menú de clic derecho, la paleta («Mostrar u ocultar árbol») o `ctrl+b`.
- Oculto queda una tira de 1 columna en el borde izquierdo con `⇥`: clic, o `Enter` con el foco en ella, lo muestra. En ASCII los iconos son `<` y `>`.
- Al ocultarlo, el foco que estaba en el árbol pasa al editor (el de otros paneles se queda); al mostrarlo vuelve al árbol. El foco nunca queda en un widget oculto. El panel de datos conserva su ancho y los resultados su alto: el espacio libre va a la columna del editor.
- Se recuerda en `layout.toml` (`sidebar_hidden = true`), también con `restore = false`. «Restablecer diseño» lo muestra.

### Barra de contexto, pestañas y foco

- Sobre el editor hay una barra con la conexión, el ambiente (con su color de `connections.toml`), la base activa como selector `base ▾`, la etiqueta `Tx: Auto` (solo etiqueta por ahora) y, si la política es `read_only`, el indicador `read_only`. Sigue a la pestaña activa y se actualiza con el evento `DatabaseChanged` y al reconectar. En MongoDB la etiqueta también dice base.
- La base se cambia con clic en la barra o `f4`: un desplegable lista `session.list_databases()` (en un worker; la activa va marcada con `●`; flechas, Enter, o una letra para saltar) y aplica `session.use_database()` con notificación de éxito o error.
- Las pestañas de editor se llaman `Consulta N [conexión]` y llevan: icono de consola `❯`, título, `●` si el texto cambió desde que se creó o se ejecutó por última vez (modificada), y `×` para cerrar (clic en la `×` cierra esa pestaña, no la activa). Toda la pestaña se pinta con el fondo del ambiente (con 4.5:1) y entre pestañas queda exactamente 1 celda (`#editors Tab` sin relleno y con margen derecho de 1; el espacio interior va dentro de la etiqueta). La activa se distingue por el subrayado; el subrayado de debajo toma el color del ambiente (verde en develop, rojo en production, según el color configurado) y es el primario sin conexión; las inactivas usan el color de texto normal. Con muchas pestañas la barra se desplaza y deja a la vista la activa.
- Las pestañas del panel de datos usan la misma etiqueta (icono `▦` tabla o `◫` vista; `●` mientras hay filtros WHERE/ORDER BY escritos y sin aplicar), una segunda línea con el subrayado del ambiente bajo la activa y marcas `‹` y `›` cuando hay pestañas fuera de vista (clic en una marca activa la siguiente oculta de ese lado). `ctrl+alt+left` y `ctrl+alt+right` (circulares) cambian de pestaña en los editores o, con el foco dentro del panel, en las de datos.
- Al conectar (por Enter, menú, contraseña o API) y al abrir una consola el foco queda en el editor.
- Autocompletado en PostgreSQL: el catálogo ofrece como «bases» los esquemas de la base activa (`list_schemas`); al escribir `esquema.` se piden sus tablas y vistas (`list_tables`/`list_views`) y las columnas con `describe(tabla, esquema)`. Las tablas sin calificar son las del esquema actual. MySQL, MariaDB y MongoDB siguen usando `list_databases`.
- El popup de autocompletado se cierra al abrir cualquier modal y no se muestra mientras haya uno abierto.

### Menús contextuales

Clic derecho en el editor, los resultados o el árbol. Se eligen con clic (botón abajo y arriba sobre la misma fila), flechas, `Home`/`End`, `Enter`, `Esc` (cierra el submenú o el menú), `→` y `←` para el submenú, o la letra subrayada. Un clic fuera cierra. El menú se coloca junto al puntero y se voltea o desplaza para no salirse de la pantalla (probado de 60x20 a 200x60). Un nivel de submenú, que se abre al pasar el ratón, con `Enter` o `→`. Los ítems no aplicables aparecen atenuados y no se pueden elegir.

| Zona | Ítems |
|---|---|
| Editor | Cortar, Copiar, Pegar, Seleccionar todo, Ejecutar, Ejecutar todo, Explain, Explain Analyze, Historial, Exportar (CSV, JSON, todo el resultado) |
| Resultados | Copiar celda, fila, columna, Copiar como (CSV, JSON), Ordenar (ascendente, descendente), Siguiente página, Exportar |
| Árbol: conexión | Conectar, Desconectar, Reconectar, Nueva consola, Recargar, Editar conexión…, Duplicar…, Eliminar…, Nueva conexión…, Olvidar contraseña guardada, Copiar nombre |
| Árbol: carpeta | Abrir / expandir, Nueva conexión aquí…, Renombrar carpeta…, Copiar nombre |
| Árbol: zona vacía | Nueva conexión…, Gestor de conexiones…, Ambientes y políticas…, Importar de DataGrip… |
| Árbol: base | Abrir, Hacer activa, Nueva consola, Recargar, Copiar nombre |
| Árbol: tabla o vista | Abrir datos (`enter`), `SELECT * ... LIMIT 100` en nueva consola, Contar filas, Ver DDL, Copiar (nombre, nombre calificado, SELECT), Exportar datos…, Recargar, Propiedades, y bajo «Peligroso»: Vaciar (TRUNCATE) y Eliminar (DROP TABLE o DROP VIEW) |
| Árbol: columna, grupo | Copiar nombre; Recargar (grupo) |
| Árbol: cualquier zona | además, «⇤ Ocultar árbol» al final |
| Panel de datos (celdas) | Con clave: Editar, Poner NULL, Deshacer cambio de la celda, Borrar fila, Duplicar fila como nueva. Siempre: Copiar celda, fila, columna, Recargar, Página anterior y siguiente, Exportar…, Cerrar pestaña |

Desconectar cierra la sesión (pide confirmación con una transacción abierta y se niega con una ejecución o exportación en curso). Recargar vuelve a listar las bases o tablas del nodo e invalida el autocompletado.

Paleta (`ctrl+p`): ejecutar, ejecutar todo, cancelar, política al fallar (parar, continuar, rollback; se ve en la barra de estado), nueva y cerrar pestaña, recargar configuración, reconectar, exportar CSV y JSON, barra lateral, cambiar de base, begin, commit, rollback y ayuda.

### Gestor de conexiones (P6)

Se abre con `alt+c` (`connections` en `keymap.toml`), la paleta (`Gestor de conexiones`, `Nueva conexión`, `Editar conexión`, `Ambientes y políticas`, `Importar de DataGrip`) o el clic derecho del árbol (conexión, carpeta y zona vacía). Todo escribe con `tdb_config` (`update(..., backup=True, expected=huella)` y `update_policies`), nunca a mano, y usa el directorio de config de la app (`--config-dir`, `$TDB_CONFIG_DIR`...).

- **Pantalla del gestor** (`conn_manager.py`, `ConnectionManager`): árbol de carpetas y conexiones (punto y ambiente con su color) a la izquierda, resumen sin secretos a la derecha y botones: Nueva conexión, Editar, Duplicar, Eliminar, Mover… (carpeta con autocompletado), Renombrar carpeta (incluye subcarpetas), Ambientes… e Importar DataGrip….
- **Formulario** (`conn_form.py`, `ConnectionForm`, modal grande con pestañas). *General*: nombre, carpeta (sugiere las existentes), motor (propone 3306, 5432 o 27017 si el puerto está vacío o conserva el del motor anterior), host, puerto, usuario, base, ambiente (el de una conexión nueva es el primero con política al menos `strict`) y la contraseña. *Túnel*: ninguno, SSH (host, puerto, usuario, llave, salto con IPv6 entre corchetes) o proxy SOCKS5 (host, puerto 1080 por defecto, usuario y contraseña opcionales). *Seguridad*: ambiente, política y sus reglas, `read_only` (solo se muestra: sale de la política). *Avanzado*: TLS `disabled`/`required`/`verify_ca`/`verify_full` (`disabled` limpia las rutas, `required` no usa CA, `verify_*` la exige) y `authSource` (solo MongoDB). El id sale de `slugify_id(nombre)` y no cambia al editar.
- **Validación en vivo** (`conn_model.py`, sin Textual): el formulario se arma como `dict` y lo valida `Connection.from_dict`; cada error del contrato se asigna a su campo (se sustituye el valor malo por uno neutro y se repite, así salen varios a la vez). El error aparece bajo el campo (líneas siempre montadas, las alturas no cambian al enfocar). `Guardar` con errores no escribe: muestra todos, salta a la primera pestaña con error y avisa. Nunca hay una clave de contraseña en el `dict`.
- **Probar conexión**: botón en un worker con spinner; llama `tdb_session.test_connection(conn, password=, proxy_password=, read_only=)` (inyectable: `TdbApp(connection_tester=...)`). Muestra versión, latencia y el texto de `tls` tal cual (`—` si no hay), o el motivo del fallo; no guarda nada. Contraseña tecleada, o la del llavero (la lee la sesión, solo lectura) si el campo está vacío en una edición; el texto tecleado se quita de cualquier mensaje y aviso.
- **Contraseña**: campo enmascarado y casillas excluyentes «Recordar en el llavero» (pone `secret_ref = tdb/<id>`) y «Pedir siempre» (sin `secret_ref`; al guardar se olvida la guardada). En edición el campo vacío no cambia nada; «Olvidar contraseña guardada» usa el flujo existente. La del proxy va bajo `tdb/<id>-proxy` (recortado al tope del contrato) y, si esa referencia ya la usa otra conexión, la edición crea una propia.
- **Guardar** (`conn_ops.py`, mixin `ConnOps`): en un worker, primero políticas y luego conexiones, `.bak` en la primera escritura del proceso y `expected=fingerprint` tomado antes de leer. Si el archivo cambió fuera, `ConfigChanged` no escribe: ofrece recargar y el formulario conserva lo tecleado para pulsar Guardar otra vez. El llavero se escribe solo después de que la configuración se guardó bien; si falla, aviso y la configuración queda.
- **Sesión abierta**: cambiar motor, host, puerto, usuario, túnel, TLS, `authSource` o ambiente pide «Guardar y reconectar» (cierra la sesión y conecta con los datos nuevos); con transacción abierta o una ejecución o exportación en curso se bloquea con un aviso.
- **Eliminar**: confirma y avisa de sesión abierta (se cierra), transacción (se descarta), consolas abiertas (se cierran) y contraseña guardada (casilla para borrarla). En producción (`is_production`) hay que escribir el nombre exacto. Primero se escribe la configuración; después se cierra la sesión y las consolas y se olvidan las contraseñas, y una referencia (de la conexión o de su proxy) que otra conexión usa nunca se borra.
- **Duplicar**: pide el nombre, no copia la contraseña y, si el original tenía `secret_ref`, la copia recibe el suyo (`tdb/<id nuevo>`); el bloque del proxy se mantiene porque el contrato exige `user` y `secret_ref` juntos.
- **Ambientes y políticas** (`EnvironmentsModal`): nombre, color (hex o nombre), política (existente o nueva) y plantilla `open`, `strict` o `read_only` (`apply_policy_template`). Un ambiente nuevo parte de la plantilla `strict`; una política más laxa que el piso seguro, o reescribir una política que usan otros ambientes, pide confirmar. Eliminar un ambiente con conexiones falla con el motivo. Las sesiones abiertas conservan la política anterior hasta reconectar (la tui lo avisa).
- **Llavero**: la tui no importa `tdb_secrets`. Para borrar usa `forget_password` (inyectable) y para guardar un hook `TdbApp(store_password=fn(ref, valor))`, o `tdb_session.store_password` si existe. Hoy `session` no lo expone: sin hook la contraseña de la conexión se guarda en memoria y se entrega al abrir la sesión como `PasswordAnswer(valor, remember=True)`, así que «Recordar» la escribe en el llavero al conectar bien (solo si el llavero no tiene una válida: no reemplaza una guardada que aún funciona). La contraseña del proxy no tiene esa vía y no se guarda hasta que exista `session.store_password`.
- **Importar de DataGrip** (`import_screen.py`, `ImportModal`; lógica en `conn_ops.py`): campo con la ruta de la carpeta `.idea` (acepta `~`), «Ensayo» (`import_datagrip` en un worker; muestra conexiones encontradas, grupos, cuántas con túnel, nuevas frente a ya existentes, omitidas con su motivo y avisos; nunca contraseñas ni escribe nada) y «Aplicar» (habilitado tras un ensayo con conexiones nuevas; pide confirmación y ejecuta `apply_import(..., merge=True)` en un worker con copia `.bak` y bajo el bloqueo de `tdb_config`; después recarga configuración, árbol y gestor). Errores como texto en el modal y aviso de error, sin traceback. Límite: `apply_import` no crea políticas para ambientes nuevos si `policies.toml` ya existe; el ensayo lo detecta (`import_blockers`), lista las políticas que faltan y deja «Aplicar» deshabilitado (créalas en «Ambientes…» y repite). Los comandos `topodb-import --idea-dir ... [--apply --merge]` siguen disponibles.
- **Pruebas**: `tests/test_tui_connmgr.py` (22: validación por campo, crear/editar/duplicar/eliminar con clics reales y llavero falso, contraseña ausente de TOML, `.bak` y avisos, probar feliz y con error, cambio externo, reconectar y transacción, producción con nombre exacto, proxy compartido, ambientes, TLS, mover y renombrar, 60x20 y 200x60).

### Atajos personalizables (`keymap.toml`)

Archivo opcional `~/.config/tdb/keymap.toml` (mismo directorio de config). Solo escribe las acciones que quieras cambiar; las teclas de una acción sobrescrita **reemplazan** las de fábrica (las demás acciones no cambian).

```toml
schema_version = 3

[keys]
execute = ["ctrl+enter", "f5"]   # deja de responder ctrl+e y super+enter
execute_all = ["f12"]            # f6 queda libre (f7 es EXPLAIN)
next_page = ["pagedown"]
```

Acciones disponibles (clave -> acción): `execute`, `execute_all`, `cancel_run`, `new_tab`, `close_tab`, `prev_tab`, `next_tab`, `notifications`, `next_mark`, `prev_mark`, `mark_detail`, `toggle_sidebar`, `focus_left`, `focus_down`, `focus_up`, `focus_right`, `reconnect`, `next_page`, `export_csv`, `export_json`, `export_all`, `history`, `explain`, `explain_analyze`, `schema_diff`, `complete`, `toggle_editor_mode`, `forget_password`, `connections`, `pick_database`, `help`, `quit`, `toggle_data_panel`, `data_reload`, `data_prev_page`, `data_next_page`, `copy_cell`, `copy_row`, `sort_column`, `submit_edits`, `revert_edits`, `set_null`.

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

Cada tema pinta el contenido sobre su fondo original (`canonical_theme`; mocha `#1e1e2e`), el árbol y los huecos en el tono más oscuro (mantle, `#181825`) y las barras y la selección un escalón más claro. Textual usa el escalón claro como fondo de contenido, por eso se corrige al registrar los temas. `catppuccin-*`, `dracula`, `tokyo-night`, `nord` y `gruvbox` resaltan con sus colores de sintaxis publicados (aclarados solo si no alcanzan 4.5:1); los demás derivan la sintaxis de los colores de la interfaz. Los números SQL se pintan como números (se corrige el patrón de la consulta de Textual).

```toml
theme = "catppuccin-latte"   # nombre de un tema registrado
icons = "unicode"            # "unicode" (por defecto) o "ascii", sin exigir Nerd Font

[environments]
harmonize = true             # false: usa el color de connections.toml tal cual
```

- `TDB_ICONS=ascii` (o `unicode`) manda sobre `icons` del archivo.
- Archivo inválido (TOML roto, clave desconocida, tema inexistente, `icons` incorrecto): la tui arranca con `catppuccin-mocha` e iconos unicode, notifica `theme.toml:LÍNEA: campo: mensaje` y nunca muestra traceback. `ctrl+p` > «Recargar configuración» también relee el tema.
- `ctrl+p` > «Cambiar tema» abre un selector con vista previa en vivo: al moverte con las flechas el tema se aplica al instante, `Esc` restaura el original y `Enter` lo confirma. Al confirmar se guarda en `theme.toml` cambiando solo la línea `theme` (o agregándola) con escritura atómica y permisos 0600. Si el archivo existe pero es inválido no se toca: el tema vale solo esa sesión y se avisa con una notificación.
- Todo color del CSS sale de variables del tema (`$surface`, `$panel`, `$primary`, `$error`...) y de variables derivadas `$tdb-*` (`tdb-muted`, `tdb-ok`, `tdb-warn`, `tdb-orange`, `tdb-bad`, `tdb-info`, `tdb-on-primary`, `tdb-on-danger`) que `theme.py` calcula por tema con `ensure_contrast`: el texto cumple WCAG 4.5:1 sobre fondo y superficie (también en latte). Los únicos hex literales del paquete viven en `theme.py`; `tests/test_tui_theme.py` falla si aparece otro en un CSS o en un estilo de Rich.
- El color de cada ambiente (`environments.color`) se armoniza con el tema activo (`harmonize_color`) antes de usarse en pestañas, insignia de la barra de contexto, árbol, borde del editor y barra de estado. Si es saturado (saturación HSL de 50 % o más) o está a 35° de tono o menos de un acento (`red`, `peach`, `yellow`, `green`, `teal`, `blue`, `mauve`, `pink`), se usa ese acento (`#ffff00` da `yellow`, `#008000` da `green`, `#ff0000` da `red`); si no, se mezcla 70 % del color (saturación al 80 %) con 30 % del fondo, y los grises solo se mezclan. Fuera de Catppuccin los acentos son los roles del tema. El texto pasa además por `ensure_contrast` (4.5:1; en latte los acentos claros se oscurecen) y las insignias eligen texto legible sobre ese fondo. `[environments] harmonize = false` deja el color tal cual (el contraste del texto se sigue ajustando). Los temas ANSI no cambian. El borde del editor mide 1 celda y siempre es fino (`round`): con el foco toma el color del ambiente; sin foco es neutro (`$panel`). `tab` y `shift+tab` saltan de panel en panel sin parar en los divisores ni en las barras de pestañas (siguen enfocables con el ratón); las pestañas se cambian con `ctrl+alt+left`/`ctrl+alt+right`, que con el foco en resultados alterna Resultados y Mensajes. Un ambiente sin color propio (el gris neutro) toma verde, amarillo o rojo del tema según el nombre (`local`, `dev/staging/qa/test`, `prod`).
- Resaltado del editor: `text_area_theme` registra un `TextAreaTheme` por tema (palabras clave mauve, cadenas green, números peach, comentarios overlay en cursiva, funciones blue, operadores sky; cursor, línea actual, selección y paréntesis coherentes) válido para SQL y JavaScript (MongoDB). Los tonos oficiales se respetan; solo se aclaran u oscurecen cuando no alcanzan 4.5:1 sobre el fondo del editor (pasa en latte y en parte de frappe).
- Modales: tarjeta con borde `round`, título con icono en la primera línea, cuerpo con scroll, botones fijos abajo y fondo atenuado. Caben en 60x20 y en 200x60. El motivo del guardia lleva el color de su severidad: `allow` verde, `confirm` amarillo, `confirm_typing_name` naranja, `block` rojo; el SQL va en un bloque con palabras clave resaltadas. «Ejecutar» es primario, y de peligro (rojo) en producción o cuando exige teclear el nombre.
- Botones planos de una línea (`ui.ActionButton`): `Ejecutar ⏎`, `Cancelar esc` (tecla atenuada), foco en vídeo inverso, subrayado al pasar el ratón y deshabilitado en cursiva atenuada.
- Los nulos del resultado se muestran como `<null>` atenuado.

### Texto ajeno: literal e inofensivo

Nada que venga de la base, del servidor, de los archivos de configuración o del usuario se interpreta como marcado ni llega a la terminal como control.

- **Marcado.** `DataTable` (celdas y encabezados), `Tree` (etiquetas), las opciones de `Select`, los tooltips y `Static`/`Label` sin `markup=False` leen todo `str` como marcado (`a[/]b` cerraba la app y `[@click=app.quit]x[/]` creaba una acción). A esos sitios llega siempre un `Text`. En cuadrículas y opciones se arma con `ui.cell_painter(widget)`; `tests/test_tui_structure.py` impide pasar un `str` a `add_row`, `add_column` o `add_columns`.
- **Controles en cuadrículas.** `model.visible_text` cambia cada carácter de `model.UNSAFE_RE` (C0, DEL, C1, U+061C, U+200E/F, U+2028/9, U+202A-E, U+2066-9) por un marcador atenuado (`↵`, `⇥`, `␍`, `␛`, `<U+202E>`; en modo ascii, escapes `\n`, `\x1b`, `\u202e`) y recorta a `MAX_CELL` sin partir un marcador. U+200D, U+00A0 y U+3000 quedan intactos. `cell_text` no cambia: portapapeles, editor de celda y `same_value` reciben el valor real.
- **Última barrera.** Rich y Textual solo quitan BEL, BS, VT, FF y CR. `output_filter.ControlFilter` (registrado en `TdbApp.get_line_filters`) quita el resto de `UNSAFE_RE` de todo lo que pinta cualquier widget: árbol, editor, pestañas, barras, avisos, modales y marcas de ejecución. Todos ocupan cero celdas, así que la disposición no cambia.
- Una carpeta de conexiones se divide por `/`: es la jerarquía del gestor, no marcado.

## Fase 7.3: paneles, árbol de esquema y datos de tabla

### Paneles redimensionables

Hay tres divisores: barra lateral | zona central, editor | resultados y editor | panel de datos. Se arrastran con el ratón (botón abajo, mover, soltar; funciona bajo tmux con `mouse on`), y con foco (clic o `tab`) responden a flechas (1 celda), `shift`+flechas (8 celdas) y `Home` (restaura ese divisor). El divisor se pinta con un agarre en el centro, cambia de color al pasar el ratón o al enfocarlo y pide el cursor `ew-resize` o `ns-resize` a las terminales que lo soportan. «Restablecer diseño» (paleta) vuelve a los valores de fábrica: barra lateral de 34 columnas, 40 % del alto para el editor y 60 % para resultados, y panel de datos a la mitad. Un `results` guardado en `layout.toml` manda sobre el reparto de fábrica.

- Mínimos (medidas exteriores, con borde): barra lateral 16 columnas, zona central 30, editor+resultados 24, panel de datos 30, editor 6 filas, resultados 7. Si la pantalla es más chica que la suma de los mínimos (p. ej. 60x20 con el panel abierto) el espacio se reparte a partes proporcionales y ningún panel llega a 0. El tamaño se vuelve a acotar al redimensionar la terminal sin perder la preferencia guardada.
- Persistencia: `layout.toml` en el directorio de estado de la tui (`$XDG_STATE_HOME/tdb`, o `~/.local/state/tdb`; se puede inyectar con `TdbApp(state_dir=...)`). Claves `sidebar`, `results`, `data` (celdas) y `sidebar_hidden` (solo si el árbol está oculto). Se escribe al soltar el divisor o al restablecer, por reemplazo atómico (0600). Un archivo corrupto (TOML roto, tipo o rango inválido, clave desconocida) se ignora con una advertencia y se usan los tamaños de fábrica; no se sobrescribe hasta que el usuario mueva algo.

### Árbol de esquema

El árbol lateral no tiene barra horizontal (`overflow-x: hidden` en todos los árboles): las etiquetas que no caben se recortan con `…` y, al resaltar un nodo largo, el tooltip del árbol muestra el nombre completo. El resto de barras usa pista `surface` y pulgar `overlay`.

conexión > bases > `tables (N)` y `views (N)` > tabla > `columns`, `keys`, `indexes` (MongoDB: base > colección > `campos`, `índices`; si la base tiene vistas, base > `collections (N)` y `views (N)`). Todo se carga al expandir en un worker con «cargando…» en el nodo; los errores salen como notificación y el nodo vuelve a poder expandirse. Las columnas muestran el tipo atenuado a la derecha y un icono de llave (`PK`) o de referencia (`FK`). La estructura de cada tabla (`session.table_info`) queda en caché y «Recargar» invalida solo la rama pedida (conexión, base, tabla o grupo).

- PostgreSQL añade el nivel de esquema: conexión > bases > esquemas (`session.list_schemas`) > `tables (N)` / `views (N)` > tabla. La base activa lleva `●` y las demás `○`: no se expanden (la conexión solo ve una base); su menú ofrece «Hacer activa» (`use_database`) y, al llegar `DatabaseChanged` (menú, `f4` o editor), el árbol se rehace y se cierran las pestañas de datos de esa conexión. En PostgreSQL el `database=` de `list_tables`, `list_views`, `table_info`, `select_table_sql`, etc. es el ESQUEMA del nodo (nunca el nombre de la base). MySQL, MariaDB y MongoDB no tienen ese nivel.
- Las cargas pasan por `LoadQueue` (`load_queue.py`): una a la vez por conexión (la sesión rechaza lo concurrente con `SessionBusy`). Un `SessionBusy` no es un fallo: se reintenta tras 150 ms (hasta 40 veces) y solo después se avisa.
- Buscador (`/` o `ctrl+f` con el foco en el árbol; en modo normal basta escribir, en modo vim no: ver «Teclas vim por panel»; módulo puro `tree_search.py`): sin distinguir mayúsculas ni acentos, resalta la coincidencia dentro del nombre (recuadro en vídeo inverso), expande los padres de cada coincidencia, colapsa el resto y deja `tables (1/12)` en cada grupo. Una línea bajo el campo muestra «N de M» (coincidencias de las tablas cargadas) o «Sin coincidencias». Modos (botón o `alt+m`, cicla): `auto` (subcadena y, si nada coincide, difuso; `lxus` encuentra `llx_user`), `subcad.` y `difuso` (subsecuencia, la más compacta). Flechas arriba y abajo recorren las coincidencias (circular) sin salir del campo, `Enter` abre los datos de la tabla actual y `Esc` (también con el foco en el árbol) limpia y restaura la expansión previa, incluidas las tablas abiertas. Solo busca en lo ya cargado: el botón `Cargar` o `alt+l` expande la base activa de la conexión por la cola serializada (en PostgreSQL carga los esquemas, hasta 15, y sus tablas). Las conexiones y bases sin coincidencias siguen visibles (colapsadas): los nodos no se destruyen.
- `Right` expande y `Left` contrae o sube al padre.

### Panel de datos de tabla

`Enter` o doble clic sobre una tabla o vista abre una pestaña a la derecha del editor (título `base.tabla [conexión]` en el color del ambiente; si ya estaba abierta se reutiliza). Barra con `WHERE` y `ORDER BY` (`Enter` aplica; se acepta la palabra clave opcional), botones `Recargar`, `◂ Ant.`, `Sig. ▸`, tamaño de página (cicla 100/200/500/1000), `Copiar celda`, `Copiar fila` y `Exportar…` (modal de «Exportar todo» con el SELECT completo y los filtros), y una línea de estado (`filas 201-400 | pág 2 | 200 por página`). Cierra con `ctrl+w` (con el foco en el panel), con la `×` de la pestaña o desde el menú de celdas; `ctrl+shift+b`/`alt+d` lo oculta o muestra. Cada `TableTab` (`data_model.py`) conserva tabla, base, `TableSchema` (con la clave primaria), página, filtros y los cambios pendientes.

- Todo SQL sale de la sesión (`select_table_sql`, `count_rows_sql`, `table_ddl`, y los de vaciar/eliminar) y se ejecuta con `plan()` + `run()` como el editor, con el mismo guardia y las mismas confirmaciones. Los datos de tabla no pasan por el panel de resultados ni por el log de mensajes del editor: `RunState.sink` desvía el cursor al panel de datos. Comparten el candado de «una ejecución a la vez».
- Los filtros son texto del usuario concatenado por la sesión: antes de confirmar o ejecutar, la tui exige que el plan sea una sola sentencia y (en SQL) un `SELECT`; si no, rechaza sin ejecutar.
- Paginación: se pide `LIMIT tamaño+1 OFFSET página*tamaño`; la fila de más solo marca «hay otra página». Una página fallida deja la anterior.
- «Exportar datos…» pide `select_table_sql(limit=None, offset=0)`: todo el contenido, sin tope ni aviso. Si la sesión rechaza el SELECT, se avisa y no se abre el modal.
- Cuando el usuario declina o el guardia bloquea una carga lateral (datos, conteo, vaciar, eliminar) sale un solo aviso (`RunSink.reported`): el de la cancelación o el bloqueo, no además un «No se pudo…».
- «Contar filas» ejecuta `count_rows_sql` y notifica el número (y lo muestra en el estado si la tabla está abierta). «Ver DDL» abre un modal de solo lectura con resaltado SQL y «Copiar». «Propiedades» lista columnas, clave primaria, índices y claves foráneas.
- Vaciar y Eliminar piden primero un modal propio («Se eliminarán todas las filas de db.tabla. Esta acción no se puede deshacer»; botón de peligro rojo, foco en Cancelar) y luego pasan por el guardia, que puede pedir otra confirmación o bloquear (se muestra su modal y no se ejecuta). En MongoDB el modal dice «documentos» y Vaciar es `deleteMany({})` (el guardia lo trata como `delete_without_where`). Vaciar no aparece en vistas (Eliminar vista usa `drop_view_sql`). Tras eliminar se recarga la rama del árbol (base o esquema) y se cierran las pestañas de esa tabla; tras vaciar, la pestaña abierta recarga su primera página. Solo se habilitan si la sesión ofrece `truncate_table_sql` y `drop_table_sql` (`drop_view_sql` para vistas); si no, aparecen atenuadas con el aviso «pendiente de API de citado». La tui nunca cita identificadores.


### Cuadrícula editable (P5)

La pestaña de datos de una tabla o colección se edita como en DataGrip. Todo cambio es local hasta `Submit`.

- **Nada se pierde sin preguntar.** Cerrar la pestaña, desconectar, vaciar o eliminar la tabla, cambiar de base en PostgreSQL y editar (con reconexión) o borrar la conexión avisan de los cambios pendientes que se perderían; declinar no hace nada. Desconectar mientras se envían cambios se rechaza.

- **Cuándo se puede:** solo con clave primaria (o única con todas sus columnas NOT NULL) completa entre las columnas mostradas, según `table_info`. Si no, o en vistas, o si el ambiente es `read_only` (política o sesión), la cuadrícula queda de solo lectura y la barra de edición dice el motivo (`Sin clave primaria: solo lectura`, `Vista: solo lectura`, `Ambiente de solo lectura`). Los resultados de consultas manuales nunca se editan. En MongoDB la clave es `_id` (inmutable, no se edita) y solo se editan escalares simples (int, long, double, string, bool): los anidados (llegan como texto JSON), fecha, decimal, ObjectId, binario, uuid, regex y timestamp, y los campos con `$` o punto, son de solo lectura porque escribir texto cambiaría su tipo BSON; en filas nuevas `_id` sí se puede escribir. La conversión usa el tipo del valor original.
- **Editar:** `F2`, `Enter` o doble clic sobre la celda abre un `Input` sobre ella con el valor actual (`F2` solo actúa con el foco en la cuadrícula; en el resto sigue siendo «Exportar CSV»). `Enter` confirma el cambio local, `Esc` lo cancela, `ctrl+0` (o `alt+0`) pone NULL. El texto se convierte según el tipo de `table_info` (entero, decimal, flotante, booleano `true/false/1/0/sí/no`, texto); un valor inválido avisa y deja el campo abierto sin cambiar nada. NULL en una columna NOT NULL se rechaza. Enter sin escribir sobre un NULL lo deja NULL.
- **Resaltado:** celdas con cambio y filas nuevas en el color de aviso del tema (`tdb-warn`); filas marcadas para borrar, tachadas. La pestaña lleva la marca de «modificada» mientras haya pendientes.
- **Barra de edición** (`grid_edit.py`): `Submit` (`ctrl+s`), `Revert` (`ctrl+z`), `+` (fila nueva editable al final, columnas vacías = valor por defecto del servidor), `−` (marca la fila para borrar; otra vez la desmarca; una fila nueva se descarta) y el contador «N cambios pendientes». `ctrl+s` y `ctrl+z` solo responden con el foco en la cuadrícula. Las teclas son `submit_edits`, `revert_edits` y `set_null` en `keymap.toml`.
- **Submit** (`table_edits.py`): arma el `ChangeSet` (cada UPDATE y DELETE con la clave ORIGINAL de la fila aunque se haya editado la clave, más los INSERT), llama `Session.preview_edits` y SIEMPRE muestra `PreviewEditsModal` (SQL resaltado con scroll, número de cambios, resumen; foco en Cancelar). Solo `Enviar` llama `Session.apply_edits` en un worker con actividad visible («aplicando cambios en…» en la barra y spinner en la pestaña). `ConfirmationRequired` abre `ConfirmRunModal` (con `confirm_typing_name` hay que escribir el nombre exacto) y reintenta el MISMO `ChangeSet` con `Confirmation(plan_id, typed)`. `esc` durante el envío llama `session.cancel()`: el servidor hace rollback, los pendientes se conservan y el aviso dice «Ediciones canceladas, nada se aplicó» (si el envío ya terminó, `esc` no hace nada). Éxito: aviso con cambios y tiempo, pendientes limpios y recarga de la página (el cursor del driver queda cerrado tras `apply_edits`). `EditFailed` (rollback), `PlanRejected`, `SessionBusy`, `ConnectionLost` u otro error: notificación de error con el mensaje y los pendientes se CONSERVAN.
- **Descartar:** recargar, cambiar de página o de tamaño, aplicar filtros y cerrar la pestaña con pendientes piden confirmación (`ChoiceModal`), también al cerrar una pestaña restaurada y sin cargar que trae pendientes guardados. `ctrl+q` pregunta si hay pendientes que NO se van a guardar (producción, `restore = false`, estado olvidado, `theme.toml` ilegible o valores que no caben en `session.toml`); los que sí se guardan no preguntan. `TableTab.set_page_rows` limpia el buffer como red de seguridad, así que ninguna recarga posible deja índices viejos.
- **Pendientes persistentes** (`pending_state.py`, `restore.py`): los cambios pendientes de cada pestaña de datos se guardan en `session.toml` (campo `pending`, JSON por clave original de fila: texto original y valor nuevo de cada celda editada, borrados por clave y filas nuevas). En ambientes de producción NO se guardan; `restore = false` desactiva todo el guardado. Al reabrir, la pestaña queda como «Cargar datos» con los pendientes sin aplicar; al cargarla se reaplican con el aviso «N cambios pendientes recuperados». Una fila que ya no existe, con la clave repetida o cuyo valor original cambió se descarta con un aviso (también si la tabla dejó de ser editable). Los valores nuevos viajan en claro en `session.toml` (0600). Un valor que no cabe en JSON sin perder el tipo hace que esa pestaña no guarde pendientes.
- **Menú contextual de celda:** Editar, Poner NULL, Deshacer cambio de la celda, Borrar fila, Duplicar fila como nueva (sin las columnas de la clave, que se completan a mano) y Copiar. Copiar usa el valor pendiente.
- **`json`, `jsonb` y arreglos de PostgreSQL:** ver «Texto del servidor».
- Modelo puro en `edit_model.py` (`EditBuffer`, `coerce`, `edit_block`, `build_change_set`), widgets en `grid_edit.py`, modal en `edit_screens.py`. La tui no importa `tdb_driver`, el guardia ni `sqlparse`.
- Límites: cualquier repintado de la cuadrícula (por ejemplo, la página de otra pestaña) cierra el campo abierto y pierde lo escrito; los índices pendientes son de la página cargada (por eso se descartan al cambiar de página); las claves que no son tipos del contrato (fecha, decimal, ObjectId) viajan como texto y, si el servidor no las reconoce, el cambio falla con rollback sin tocar nada; no hay edición por lotes de varias celdas ni de columnas de otras tablas (JOIN); la vista previa es solo para mostrar, el envío real usa consultas parametrizadas.

## Texto del servidor (`json`, `jsonb` y arreglos de PostgreSQL)

El driver los entrega como `JsonText` y `ArrayText` (`tdb_contracts.ServerText`, un `str`). La tui decide con `isinstance`, nunca por el nombre del tipo, y no llama a `nested()`. MySQL y MongoDB no cambian.

- **Se ve y se copia** el texto exacto del servidor (`{"a": 1}`, `{x,NULL}`) en resultados, datos, celda, fila, columna, CSV, TSV y Markdown; los saltos de un `json` salen con las marcas de siempre. Un `null` de JSON se ve `null` y el NULL de SQL, `<null>`. Copiar como JSON o NDJSON entrega los valores originales a `tdb_export`.
- **Solo lectura**, también los escalares (`5`, `"txt"`, `true`): no se editan, no admiten «Poner NULL» y «Duplicar fila» no los copia. Una celda NULL se edita como cualquier otra. Una fila con clave `json` o arreglo se puede borrar o editar en sus otras columnas: la clave viaja como `str` plano.
- **Copiar como INSERT** entrega `str` plano (`RowChange` no admite subclases).
- **Números:** un `json`/`jsonb` que es solo un número ordena como número y entra en suma y promedio sin perder dígitos (`model.json_number`: `int` o `Decimal`). `"5"`, `true` y los exponentes de más de 1000 se tratan como texto.
- **Filtrar por selección** pasa los valores sin convertir.
- **Pendientes guardados** por una versión anterior cuya clave era un arreglo o un documento JSON, o que editaban un escalar `jsonb`, se descartan con el aviso habitual al cargar la tabla.

## Selección y copia en las cuadrículas (P7)

- `grid_select.py`: `SelectableTable`, base de la cuadrícula de datos y de resultados. La selección va de un ancla al cursor (bloque, filas o columnas); moverse sin extender la limpia, salvo en Visual. Resaltar solo repinta (`grid--selection`), sin cambiar anchos. Usa las cachés privadas `_row_render_cache` y `_line_cache` de Textual 8.2.8. Los mensajes fijan la cuadrícula como remitente: Textual no sube un mensaje más allá de su remitente y los paneles la llaman desde sus manejadores.
- `grid_copy.py`: copia en un worker. Serializa `tdb_export.render_selection`; `INSERT` sale de `session.preview_edits` en lotes de 5000. Topes `MAX_CELLS` y `MAX_BYTES`; solo lo cargado; nada va al historial ni a registros. El guard de fórmulas va activo en CSV y TSV.
- Preferencia en `theme.toml` `[copy]` (`format`, `headers`, `null`); al cambiarla desde la interfaz solo se reescribe esa clave.
- Bloques: el activo va de ancla a cursor y `ctrl`+clic fija otros (`selection_rects`, tope `MAX_BLOCKS`). Copiar exige que formen tabla (`table_region`).
- `grid_stats.py` (puro): suma exacta con `int` y `Decimal`, `float` solo si ya hay alguno; excluye `bool`, NULL, texto (salvo un `JsonText` numérico) y no finitos. Solo hasta `MAX_CELLS`.
- NULL y borrar (`table_edits._on_selection`): solo el búfer de pendientes, con tope `MAX_CHANGES` comprobado al seleccionar y la selección repuesta tras repintar.
- Filtrar (`table_actions.filter_by_selection`): una columna; el texto del WHERE lo devuelve `session.filter_condition` y se aplica por el flujo normal (guard y un único SELECT).

## Base por consola, orden de pestañas y botón Ejecutar

- `console_db.py`: `SqlEditor.database` es la base de la consola. `_launch` y «Exportar todo» llaman `use_if_needed` en el worker, antes de planear; en PostgreSQL lanza en lugar de cambiar. La base de una consola solo cambia por acción del usuario o por lo que pase durante su propia ejecución, nunca por un `DatabaseChanged` suelto (al reconectar pisaría la de otra).
- Barra de contexto: zona `run` («Ejecutar»/«Detener», mismo ancho), primera para que no la recorte un editor angosto.
- Destello: `exec_feedback.flash_tab` (`FLASH_SECONDS`), estilo invertido sin cambiar anchos.
- Orden de pestañas: `_move_console` mueve `Tab` y `TabPane` con `move_child` (no desmonta el editor) y usa `Tabs._highlight_active`, privado de Textual (en el canario `test_tui_textual_internals.py`).
- `session.toml`: añade `[[consoles.marks]]` y `[[notices]]` sin subir de versión; lo dañado se descarta sin perder las consolas. `Notice.private` marca lo surgido con producción de por medio y no se guarda.

## Qué se ejecuta y cómo va (P2, P2b, P2c)

- **Resalte de la sentencia.** Con retardo de 150 ms tras mover el cursor o editar, la tui pide `session.statements(...)` (nunca `plan()`, sin historial) con la misma petición que `f5` y calcula lo que se ejecutaría: la selección si hay, si no la sentencia del cursor. El fondo sutil sobre esas líneas está apagado de fábrica (`TdbApp.statement_highlight`); se activa en la paleta con «Resaltar la sentencia a ejecutar» y vale hasta salir. La barra de estado dice «Ejecutará: línea N» o «líneas N-M». Mientras se escribe no hay análisis: el resalte se oculta y reaparece al pausar. Sin sesión, o si `statements` falla, no se pinta nada. Núcleo puro en `marks.py` (`target_of`), colores en `theme.py` (`statement_bg`, `cursor_statement_bg`).
- **Marcas en la línea (como DataGrip).** `SqlEditor.render_line` parte de la línea cacheada de Textual y le añade, sin cambiar su ancho, la marca en la primera celda del margen del número de línea y, tras el texto, el tiempo atenuado (`415 ms`, `3 s`, `1:07`). Estados: spinner (ejecutando, tiempo en vivo), ● en cola, ⚠ esperando confirmación o 0 filas afectadas en `UPDATE`/`DELETE`, ✓ correcta, ✗ error (con el mensaje al final de la línea), ⊘ cancelada o confirmación declinada, 🛡 bloqueada por el guard (con la regla). Con ASCII (`TDB_ICONS=ascii` o `theme.toml`): `v x ! - #` y spinner `|/-\`. Un script con varias sentencias muestra el estado de cada una. Pasar el ratón por el margen muestra el detalle (tooltip, con todas las advertencias).
- **Varias sentencias por línea.** `MarkBoard.by_row` agrupa por línea inicial (se calcula una vez por versión). El glifo es el de mayor atención (`marks.ATTENTION`: error, bloqueada, advertencia, confirmación, ejecutando, en cola, cancelada, correcta); `tail_pieces` pone primero el tiempo de cada sentencia (o su glifo) y después los detalles numerados, cada trozo con el color de su estado. Con una sola sentencia la cola no cambia. El tooltip del margen lista las que empiezan en la línea (hasta 12) y `alt+i` todas las que la cubren. `first_rows` sigue devolviendo una marca por línea: la dominante.
- **Registro por sentencia** (`runlog.py`). Al empezar cada sentencia, «Mensajes» recibe `fecha.milisegundos  base> sentencia`; al terminar, una línea por aviso del servidor y `completada en N ms` (con filas), `ERROR tras N ms: …` o `cancelada tras N ms: …`. La hora es la de emisión del evento (`SessionEventMsg.at`, reloj inyectable `TdbApp.wall_clock`). Todo es `Text` literal con los controles marcados (`model.literal_lines`); la sentencia se enmascara con `tdb_history.redact_statement` y se recorta a 4000 caracteres. Si tenía contraseñas, avisos y error pasan por la misma función, que solo tapa lo que repita su contexto (`IDENTIFIED BY …`): un valor citado suelto por el servidor se ve, igual que en la marca (el historial, que sí conoce los valores, los borra del error). `ResultsPanel` separa `message_lines` (un informe compacto por sentencia, `[i/n] OK …`, más el resumen) de lo que se pinta (`add_log`, `add_report`, `add_messages`). Las cargas laterales no se registran y nada llega a disco ni al historial. `flush_messages` entrega cada tanda (`LOG_CHUNK`) al `RichLog` en una sola escritura (cada `write` recalcula tamaño y desplazamiento) y `_tick`/`_flush_loop` ignoran `NoMatches` si la app ya cerró. Mientras «Mensajes» no se ve no se escribe nada (un `RichLog` sin tamaño guarda cada escritura y al mostrarse las pinta todas en un solo bloqueo): `MessageLog.Shown` reanuda el volcado por tandas al abrir la pestaña, sin temporizador en espera, y las entradas que `LOG_LINES` recortaría se saltan.
- **Vida de una marca.** Se conserva mientras no cambie el texto de esa sentencia: al editar se compara por prefijo y sufijo comunes, las marcas posteriores se desplazan y la que se toca se borra (huella del texto + rango). Cambiar la base activa, reconectar o desconectar borra las ya terminadas. EXPLAIN y las cargas laterales (datos de tabla, conteo) no dejan marcas.
- **Guard en tiempo de ejecución.** Al ejecutar, si `plan()` exige confirmación la sentencia queda en ⚠ «esperando confirmación» mientras el modal está abierto; confirmar pasa a spinner y luego ✓/✗; declinar deja ⊘ y no llama a `run`; un bloqueo deja 🛡 y tampoco.
- **Arreglos en la cuadrícula.** En una celda NULL o una fila nueva, un tipo que termina en `[]` se envía como texto (`{1,2}`) y lo valida el servidor (`edit_model.kind_of`).
- **Resumen de la ejecución.** «completada», «con errores» o «cancelada» (`RUN_LABEL` en `app.py`), seguido de sentencias y tiempo.
- **⚠ por advertencias del servidor (contrato v7).** `marks.attention_of` lee `StatementReport.warnings`: la marca ⚠ muestra la primera advertencia al final de la línea (`… (+N más)` si hay más), el tooltip y el detalle las listan todas, y al terminar la ejecución se registra un solo aviso con el conteo («N advertencia(s) del servidor en M sentencia(s)», severidad advertencia). El informe de la sentencia (`message_lines`) añade `ADVERTENCIAS (N)` y «Mensajes» una línea `aviso:` por cada una. Un `UPDATE`/`DELETE` con 0 filas afectadas sigue en ⚠ («0 filas afectadas»). `Mark` guarda `message`, `warnings`, `rows_affected` y `where` (conexión / base).
- **Saltar entre marcas y detalle** (`exec_feedback.py`, acciones globales de `keymap.toml`). `alt+n` y `alt+p` (`next_mark`, `prev_mark`) llevan el cursor y el scroll a la siguiente o anterior sentencia con ✗ o ⚠, de forma cíclica; `alt+i` (`mark_detail`) abre `MarkDetailModal` con estado, mensaje del servidor, advertencias, filas afectadas, tiempo, conexión y base, y un botón Copiar (`c`). Solo actúan con el foco en el editor. Decisión de teclas: `]` y `[` escriben texto en el editor (y `alt+[` es el inicio de las secuencias de escape de la terminal); `ctrl+k` es «borrar hasta el fin de línea» de `TextArea`. En modo vim siguen siendo `alt+n` y `alt+p`. Aparecen en `f1`.
- **Barra de actividad.** Al inicio de la barra de estado: spinner, conexión/base, sentencia abreviada, tiempo `m:ss` en vivo y `esc cancela`; con varias tareas (consulta, exportación con filas y filas/s, carga de datos de tabla, carga del árbol, conexión) «N en curso». Tras 3 s pasa al color de advertencia y dice «esc para cancelar». Además: spinner en la pestaña del editor que ejecuta y en la pestaña de datos que carga, y «Ejecutando… 0:07» en la línea de información de resultados hasta la primera página. Todo sale de `TdbApp.activities()` (estado de la app, sin registro paralelo) y lo anima un temporizador de Textual de 100 ms (`exec_feedback.py`) que solo corre mientras haya algo que animar, refresca solo las líneas con spinner (`refresh_lines`) y nunca cambia una altura. El rótulo de la pestaña se actualiza sin `Tab.Relabelled` (reanimaría el subrayado en cada cuadro).
- **Avisos.** «Ejecutando…», «Ejecución completada…», «N filas cargadas» y «N filas de tabla» ya no son emergentes (`notify(..., routine=True)`), pero siguen en `notifications_log` y en «Mensajes». Máximo 3 avisos visibles (se retira el más antiguo que no sea error), repetidos en menos de 1 s se fusionan (`×3`), duran 2,5 s (info), 6 s (advertencia) y 10 s (error); los errores y bloqueos nunca se fusionan. Política pura en `toasts.py`. Aspecto: una línea recortada a 60 columnas (el texto completo queda en el registro), fondo `$surface`, sin borde fino de color, barra izquierda de color por severidad, esquina inferior derecha sobre la barra de estado (configurable).
- **Centro de notificaciones** (`f10`, paleta «Centro de notificaciones», clic en la insignia): lista las últimas 200 (más reciente primero) con hora, severidad, conexión y texto completo. Botones y teclas: filtros `Todo a`, `Info i`, `Avisos w`, `Errores e` (con contador), `Copiar c` (las visibles) y `Limpiar x`; `Esc` cierra. La barra de estado lleva a la izquierda `☰ N` con las no leídas (en rojo si hay errores; sobre un ambiente de producción, en vídeo inverso); abrir el centro las marca leídas. Los avisos rutinarios nacen leídos.
- **`theme.toml`**: tabla `[notifications]` con `mode = "quiet" | "normal" | "verbose"` (quiet: solo advertencias y errores; normal: sin lo rutinario; verbose: todo) y `toast = false` (ningún aviso emergente: queda el registro, el centro y la insignia). Además `timeout_info`, `timeout_warning` y `timeout_error` (segundos, de 1 a 60; mandan sobre los tiempos de fábrica 2,5 / 6 / 10 y sobre los que fija cada aviso) y `position = "bottom-right" | "bottom-left" | "top-right" | "top-left"` (esquina de los avisos; abajo deja sitio a la barra de estado y arriba a la barra de pestañas). Un valor inválido cae a fábrica (todo `theme.toml`, como el resto de errores del archivo) con `theme.toml:LÍNEA: campo: mensaje` en un aviso de error.

## Comentar líneas (`ctrl+/`)

Acción `toggle_comment` (`ctrl+slash`, `ctrl+underscore` que es como llega `0x1F`, y `ctrl+shift+7` para teclado latino), en el menú contextual del editor y en `f1`. `comment.py` (puro) decide: `--` en SQL y `//` en MongoDB; si todas las líneas no vacías están comentadas se quitan, si no se comentan a la sangría mínima; en MySQL, MariaDB y sin conexión `--` solo cuenta seguido de blanco, control o fin de línea. En modo normal es un único `replace` entre puntos de control del deshacer. En modo vim `VimBridge.toggle_comment` teclea el cambio en el motor en una sola sesión de inserción (`type_edits`, sin límite de tamaño), así un `u` lo deshace; termina con una inserción vacía para que `.` no repita esas teclas sobre otra línea (a cambio, tras `ctrl+/` el `.` no repite nada, tampoco el cambio anterior). Solo actúa con el foco en el editor, sin modales y fuera de la línea `:`.

`keymap.py` acepta ahora en `keymap.toml` los nombres que Textual abrevia (`slash`, `underscore`, `backslash`, `at`, `minus`, `plus`).

## Modo vim

El editor tiene dos modos: **normal** (el de siempre, por defecto) y **vim**. Se alterna con `alt+v` o la paleta («Alternar editor vim/normal»), afecta a todas las consolas (también las nuevas y las restauradas) y no cambia el texto ni las marcas. Se guarda en `theme.toml`:

```toml
[editor]
mode = "vim"   # "normal" (por defecto) o "vim"
```

Al alternar solo se reescribe esa clave (el resto del archivo, incluida `[notifications] mode`, queda igual). Con `theme.toml` inválido, o escrito como `editor = { mode = ... }`, el cambio vale solo para la sesión y se avisa; una recarga de configuración con el archivo roto no cambia el modo en uso. La acción en `keymap.toml` es `toggle_editor_mode`.

Las teclas, operadores y comandos soportados son los de [`vimedit`](../vimedit/README.md). `vim_mode.py` (`VimBridge`) hace de puente: la tecla va a `VimEngine` y el `TextArea` refleja texto (un `replace` solo del tramo cambiado, así se conservan resaltado y marcas), cursor, selección y modo. `vim_actions.py` atiende `:w`, `:q` y `:run`.

### Indicadores

- Modo abajo a la derecha, a la izquierda de `^p palette` (`vim_footer.py`): `NORMAL`, `INSERT`, `VISUAL`, `V-LINE`, `REPLACE`, `COMMAND`. Ancho fijo de 9, fondo por modo con variables del tema (texto a 4.5:1), no se recorta en terminales angostas y en modo normal del editor no existe. Textual superpone los acoplados al mismo borde, así que se aparta el ancho de la tecla de la paleta, que busca por su clase interna `-command-palette` (revisar al subir de versión).
- Cursor en bloque fijo en Normal y Visual; en Insert y Replace, subrayado que parpadea (`TextArea` no tiene cursor de barra).
- Línea `:`, `/`, `?`, mensaje del motor, comando pendiente (`2d`) y `grabando @a` en el borde inferior del editor: no cambia ninguna altura.
- Una tecla sin efecto no suena: parpadea el borde inferior con el mensaje.

### Reparto de teclas (con el foco en el editor)

| Tecla | Normal y Visual | Insert, Replace y línea `:` |
|---|---|---|
| `esc` | Con comando pendiente o Visual: lo cancela. En Normal limpio: cancela la ejecución en curso | Vuelve a Normal (cierra también las sugerencias); la ejecución sigue |
| `ctrl+r` | Rehacer (en Visual sin efecto) | Insert: pegar registro. Nunca reconecta: usa `alt+shift+r` |
| `ctrl+w` | Cierra la pestaña (atajo de la app, sin preguntar, como en modo normal) | Borra la palabra anterior (en Replace sin efecto) |
| `alt+h/j/k/l` | Saltan de panel | Saltan de panel |
| `tab`, `shift+tab` | Pasa el foco al widget siguiente o anterior | Sangra; con sugerencias abiertas, `tab` y `enter` aceptan |
| `ctrl+v` | Sin efecto (bloque visual no soportado) | Carácter literal. Para pegar usa el pegado de la terminal |
| `ctrl+z`, `ctrl+y` | Sin efecto: usa `u` y `ctrl+r` | Sin efecto |
| `ctrl+enter`, `f5`, `ctrl+e`, `f6`, `f7`, `f9`, `ctrl+n`, `ctrl+b`, `alt+n`, `alt+p`, `alt+i`, `ctrl+p` y demás atajos | De la app | De la app |

`ctrl+c`, `ctrl+x`, `ctrl+a`, `pageup` y `pagedown` siguen siendo del `TextArea` (no actúan con la línea `:` abierta); el motor adopta el resultado y `u` lo deshace. Los borrados propios del `TextArea` (`ctrl+d`, `ctrl+k`, `ctrl+shift+k`, `alt+delete`, `alt+backspace`, `ctrl+backspace`) solo actúan en Insert, sin salir de él; en Normal y Visual no tienen efecto. `delete` equivale a `x` en Normal y Visual.

### Teclas vim por panel

Solo en modo vim; `alt+v` aplica al instante. En modo normal ninguna de estas letras se intercepta. Código: `vim_nav.py`. En todos los paneles siguen los atajos de la app (`f5`, `ctrl+p`, `alt+h/j/k/l`...).

| Panel (con el foco) | Teclas |
|---|---|
| Árbol | `j`/`k` bajar y subir; `h` colapsa o va al padre; `l` expande o entra al primer hijo; `enter`/`o` abren (conectar, abrir datos); `gg`/`G` primero y último (`3G` línea 3); `ctrl+d`/`ctrl+u` media página; contadores (`5j`). Escribir NO busca |
| Árbol: búsqueda | `/` o `ctrl+f` abren el buscador; `Enter` en la caja vuelve al árbol con el filtro puesto (otro `Enter` u `o` abre); `n`/`N` siguiente y anterior desde el cursor (circular); `esc` cierra y restaura |
| Resultados | `h`/`j`/`k`/`l` mover celda; `gg`/`G` primera y última fila; `0`/`^` primera columna, `$` última; `ctrl+d`/`ctrl+u` media página; contadores; `y` copia la celda y una segunda `y` seguida copia la fila (`yy`); `s` ordena la columna (`c` y `C` siguen copiando); `i`, `a`, `enter`, `u`, `dd`, `o` avisan que es de solo lectura |
| Cuadrícula de datos | Mismos movimientos y `y`/`yy`; `i`/`a`/`enter` editan la celda (si no es editable, aviso con el motivo); `u` deshace el cambio de la celda; `dd` marca la fila para borrar (otra vez la desmarca); `o` inserta una fila; `s` avisa que se ordena con `ORDER BY`; no hay `:w`: Submit es `ctrl+s` (`ctrl+z` descarta todo, `f2` sigue editando) |
| Campo de celda, filtros y buscador | Se escribe normal; `Enter` confirma, `esc` cancela (en los filtros solo `Enter` aplica) |
| Editor | Teclas de [`vimedit`](../vimedit/README.md) (abajo) |

### Comandos, ratón y cambios externos

- `:w` escribe `session.toml` al momento y quita la marca de modificada. No la quita, y lo avisa, si la consola es de producción (su texto no se guarda), si `restore = false` o si la escritura falla. `:q` cierra la pestaña y pregunta si está modificada; `:q!` no pregunta; `:wq`, `:x` y `ZZ` guardan y cierran (preguntan si no se pudo guardar). `:run` ejecuta como `ctrl+enter`; desde Visual (`:'<,'>run`) ejecuta la selección.
- Un clic mueve el cursor y sale de Visual (en Insert sigue en Insert). Arrastrar o «Seleccionar todo» entra en Visual.
- Autocompletado: solo en Insert. Al volver a Normal se cierra; `ctrl+space` en Normal avisa.
- Historial, pegado de la terminal, menú contextual, autocompletado y saltos entre marcas escriben por fuera del motor: el puente los teclea en el motor, así `u` los deshace.

### Límites

- Si esa traducción no reproduce el texto (edición de más de 50 000 caracteres, o llegar con `ctrl+r` o `ctrl+v` a medias en Insert) se crea un motor nuevo: se pierden deshacer y registros, y queda en Normal.
- Lo sintetizado por el puente entra en la macro si hay una grabándose, y `.` puede repetir una edición externa.
- `ctrl+/` es la excepción: después `.` no repite nada (tampoco el cambio anterior). Con una macro grabándose, sus teclas entran en la macro con líneas absolutas y reproducirla no equivale a volver a pulsar `ctrl+/`.
- El yank de vim va a los registros del motor, no al portapapeles; para copiar, selecciona y usa `ctrl+c`. No hay registro `"+`.
- Cada consola tiene su motor: los registros no se comparten entre pestañas y se pierden al alternar de modo o recargar el texto.
- Cada cambio de texto cuesta lo mismo que en modo normal (unos 35 ms en un script de 5000 líneas, por el resaltado de `TextArea`).
- Fuera del editor no hay `:`, búsqueda `/` en cuadrículas, modo visual ni `ctrl+w` como prefijo; el panel de mensajes no tiene movimiento vim.
- En las cuadrículas `yy` son dos `y` seguidas sobre la misma celda: la primera ya copió la celda.
- `alt+h/j/k/l` exige que la terminal y tmux o kitty no se queden con `alt`.
- `alt+v` y `alt+shift+r` llegan como `ESC v` y `ESC R` (o protocolo de kitty). En formato `modifyOtherKeys` de xterm (`CSI 27;3;118~`) Textual pierde el `alt`, igual que con los demás atajos `alt+`; la paleta siempre funciona. Sin verificar a mano en kitty+tmux.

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

## Recordar la sesión (P3)

La tui guarda lo que dejaste abierto y lo restaura al volver. Archivo: `session.toml` en el directorio de estado (el mismo de `layout.toml`: `$XDG_STATE_HOME/tdb` o `~/.local/state/tdb`; `TdbApp(state_dir=...)` lo inyecta), permisos 0600, escritura atómica, `version = 1`. Módulos: `session_state.py` (modelo puro, TOML, sin Textual) y `restore.py` (mixin `SessionRestore` de `TdbApp`).

- **`theme.toml` inválido.** La preferencia `restore` no se pierde: si el TOML se lee y `restore` es un booleano, se respeta; si el archivo no se puede leer o interpretar, `restore` no es booleano o aparece mal escrito o dentro de una tabla, no se restaura ni se guarda `session.toml` (se avisa). Sin ninguna mención a `restore` vale el de fábrica (`true`).
- **Qué se restaura.** Árbol: carpetas y nodos expandidos y nodo seleccionado (el buscador vuelve vacío). Consolas: texto, cursor, conexión, base, orden, pestaña activa y las marcas de ejecución terminadas con sus mensajes (sin tiempos; solo si el texto de la sentencia sigue igual). Pestañas de datos: tabla, base o esquema, WHERE, ORDER BY, página, tamaño y visibilidad del panel; los cambios pendientes de la cuadrícula sí (ver «Cuadrícula editable»; no en producción). Los tamaños de los divisores siguen en `layout.toml` y el tema en `theme.toml`; no se duplican.
- **Nada se conecta solo.** Las consolas quedan «desconectadas» con su contexto visible (la barra muestra la base guardada). Al ejecutar desde una consola sin sesión, la tui conecta (llavero o prompt de contraseña) y ejecuta lo pedido; la base guardada se aplica con `use_database` tras conectar y, si falla, avisa y deja la base por defecto. Las pestañas de datos nacen con el marcador «Cargar datos»: clic, `Enter`, `Recargar` o aplicar filtros las cargan (y conectan primero si hace falta); `Enter` sobre la tabla en el árbol también. Hasta entonces no se consulta nada.
- **Árbol perezoso.** Carpetas y conexiones se restauran al abrir. Bases, esquemas, grupos y tablas se expanden al aparecer, cuando esa conexión carga sus hijos (por eso el camino guardado es `kind:nombre/...`, con la conexión por id). Lo que aún no apareció se conserva en el archivo mientras la conexión exista.
- **Cuándo guarda.** Un sondeo de 0,5 s compara la captura con la última guardada y escribe cuando lleva 2 s sin cambiar; también al salir (`ctrl+q`) y ante SIGHUP (cierre de la terminal; `loop.add_signal_handler`, no activo en pruebas sin terminal). Un archivo ilegible, de otra versión o con tipos malos se ignora con un aviso y se abre limpio; no se sobrescribe hasta que cambies algo. Con la configuración rota (`config_error`) no se restaura ni se guarda esa sesión.
- **Privacidad.** El texto de las consolas va en claro en `session.toml` (0600). En conexiones de producción (`is_production`: política `read_only`, ambiente con «prod» o color rojo) NO se guardan el texto ni las marcas salvo `restore_production_text = true` en `theme.toml`; con la opción, los mensajes y advertencias del servidor de esas marcas quedan en claro en `session.toml`, y sin ella tampoco se reponen las que hubiera en el archivo. Los avisos privados y los cambios pendientes de producción no se guardan nunca. `restore = false` en `theme.toml` desactiva guardar y restaurar (no toca el archivo). Comando de paleta «Olvidar estado guardado»: borra el archivo y deja de guardar hasta reiniciar.
- **Conexiones que ya no existen.** Su consola, pestaña y caminos se omiten con un solo aviso resumido (y se quitan del archivo en el siguiente guardado).
- **Límites.** La base es una por conexión (como la sesión): si dos consolas de la misma conexión guardaron bases distintas, gana la de la consola activa. Solo se restaura el orden de las pestañas de editor tal cual están en pantalla. No hay opción de reconectar al inicio.
- Pruebas de P2b, P2c, importar, cancelar y pendientes: `tests/test_tui_mejoras_p2.py` (⚠ con advertencias falsas, saltos cíclicos, detalle `alt+i` con Copiar, avisos configurables y sus errores, ensayo y aplicar con un `.idea` sintético, ruta inválida, `esc` en el envío, pendientes ida y vuelta y descarte). Pruebas: `tests/test_tui_session_restore.py` (ida y vuelta de árbol, tres consolas con caracteres difíciles y pestaña de datos; «Cargar datos» con clic real; archivo corrupto y versión futura sin pisar el archivo; producción con y sin `restore_production_text`; `restore = false`; conexión eliminada; base inexistente; «Olvidar»; SIGHUP).

## Arquitectura

```
tdb_tui/
  app.py        TdbApp: layout, workers de hilo, eventos de sesión, menú, paleta
  flow.py       núcleo puro plan -> guardia -> confirmación -> run (falla cerrado)
  widgets.py    ConnectionTree, SqlEditor, ResultsPanel, StatusBar
  panel_focus.py mixin de la app: foco visible, saltos entre paneles y árbol oculto
  sidebar.py    cabecera del árbol con el icono de ocultar y tira para mostrarlo
  vim_nav.py    navegación vim del árbol y las cuadrículas (contadores, `gg`, `dd`, `yy`)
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
  session_state.py session.toml: modelo, TOML versionado, carga y guardado atómico (P3)
  pending_state.py cambios pendientes del grid: guardar por clave original y reaplicar
  restore.py    SessionRestore: captura, guardado con retardo, restauración y after_connect
  schema_tree.py árbol de esquema, grupos, filtro y caché de estructura
  load_queue.py cola de cargas de metadatos (una a la vez, reintenta SessionBusy)
  data_model.py modelo puro de la pestaña de datos (página, filtros, textos)
  data_panel.py panel de datos: pestañas, filtros, botones y cuadrícula
  edit_model.py buffer de cambios, tipos y ChangeSet (puro); grid_edit.py campo y barra de edición
  edit_screens.py vista previa de los cambios; table_edits.py mixin de la app (editar y Submit)
  tab_label.py  etiqueta de pestaña compartida (icono, modificada, ambiente, motor, cierre)
  tree_search.py coincidencia pura del buscador del árbol (subcadena, difuso, acentos)
  notifications.py registro de avisos (200, no leídos) y notifications_screen.py (centro)
  table_actions.py mixin de la app: árbol perezoso, datos, contar, DDL, peligro
  table_screens.py modales de DDL y propiedades
  conn_model.py  formulario de conexión, validación con los contratos, referencias del llavero (puro)
  conn_form.py   formulario con pestañas, probar conexión
  conn_manager.py gestor, ambientes y políticas, diálogos (nombre, eliminar)
  import_screen.py importar de DataGrip: ensayo y aplicar (ImportModal)
  mark_detail.py   detalle de las marcas de una línea (alt+i) con Copiar
  comment.py       comentar y descomentar líneas (puro), también tecleado en el motor vim
  runlog.py        texto del registro por sentencia de «Mensajes»
  output_filter.py filtro de salida: ningún control ni marca bidi llega a la terminal
  conn_ops.py    mixin de la app: guardar, duplicar, eliminar, ambientes, huellas y `.bak`
```

`session_factory` es inyectable (`TdbApp(session_factory=...)`); por defecto importa `tdb_session.open_session` de forma perezosa y, si no existe, notifica el error. Se invoca como `factory(connection, environment, policy, secrets=..., password_prompt=..., on_event=...)`. La contraseña se pide en un modal desde el hilo del worker, no se guarda ni se loguea. El modal incluye la casilla «Recordar en el llavero» (desmarcada por defecto) y el prompt devuelve `PasswordAnswer(value, remember)`; la sesión guarda en el llavero y avisa con `SecretSaved` (notificación «Contraseña guardada en el llavero») o `SecretNotSaved` (advertencia con el motivo; la sesión sigue abierta).

Producción visible: con `Policy.read_only` o ambiente de nombre/color de producción, la barra de estado y el borde del editor (con foco) toman el color del ambiente armonizado y se muestra "SOLO LECTURA" si la política es de solo lectura.

## Pruebas y evals

- Puerta: `uv run pytest services/tui -q` (Pilot headless con `FakeSession` de `tests/fake_session.py`, sin red; cada prueba < 2 s). `tests/conftest.py` permite sockets unix (self-pipe de asyncio) y mantiene TCP bloqueado.
- Comentar y progreso: `tests/test_tui_comment.py` (reglas por motor, bytes reales de terminal, selección, menú, MongoDB y vim en Normal, Insert y Visual), `tests/test_tui_statement_progress.py` (tres sentencias en una línea con la de en medio fallida y registro en vivo) y `tests/test_tui_restore_marks.py` (marcas de producción con y sin la opción). El eval suma 400 casos de comentar contra un oráculo léxico (incluido `u` en el motor vim), 200 de líneas compartidas, 120 de registro literal y 3 sabotajes.
- Eval: `uv run python services/tui/evals/run_evals.py`. (a) 600 escenarios aleatorios de flujo (semilla fija: alcance x decisión del guardia x entrada de confirmación correcta, vacía, con espacio, mayúsculas, salto de línea o cancelada) donde `run` solo se invoca cuando corresponde y con la confirmación exacta, más 12 por la UI real con Pilot; (b) receptividad con 2000 sentencias en ráfaga: la espera del bucle de eventos y la latencia de tecla deben ser < 250 ms; (c) cada acción asíncrona produce al menos una notificación (incluidas guardado en llavero y keymap); (d) 240 keymaps aleatorios (válidos, con tecla movida, con tecla inexistente, en conflicto con un default, en conflicto entre sobrescritas y con error del cargador): o se aplican exactamente o se cae a defaults con una notificación de error, y la tecla nueva ejecuta mientras la antigua deja de hacerlo; (e) 48 respuestas de contraseña con la casilla marcada y desmarcada, guardado correcto y fallido, donde el valor no aparece en notificaciones, logs, pantalla, ayuda ni estado. Umbral 100 %. Cada corrida agrega una línea a `evals/results.jsonl` (ignorado por git).
- Fase 5: 320 escenarios aleatorios (semilla fija, 80 trozos) de EXPLAIN, EXPLAIN ANALYZE, exportar todo e insertar del historial x decisión del guardia (permitir, confirmar, teclear, bloquear) x entrada del usuario: sin plan y confirmación exacta no se ejecuta ni se exporta, un bloqueado nunca llega a `run`/`export`, insertar no planifica ni ejecuta, y cada caso notifica. Más 22 casos de notificación nuevos en el eval de notificaciones y la prueba (`timing`) de que el autocompletado con un catálogo de 0.5 s no bloquea el bucle más de 50 ms.
- MongoDB: `tests/test_tui_mongo.py` (52 casos: envoltura de EXPLAIN, rechazo de escrituras y `$out`/`$merge`, diff, editor, árbol, exportar documentos aplanados) y en el eval 240 casos sembrados de EXPLAIN (solo lecturas, siempre envueltas, nunca `EXPLAIN` SQL) más 4 de UI (`f7`, escritura rechazada, diff, resaltado).
- Diseño: `tests/test_tui_theme.py` (contraste de 4 temas por tabla de pares, solo variables del tema, ambiente, `theme.toml`, capturas de resaltado) y `tests/test_tui_design.py` (todo modal cabe en 60x20 y 200x60, foco, Esc, variantes, tema en vivo, ANSI). Eval `tests/test_tui_design_eval.py`: renderiza cada modal y la pantalla principal en los 4 Catppuccin y mide el contraste real de cada celda (umbral 4.5:1, 100 %).
- Modo vim fuera del editor, foco y árbol oculto: `test_tui_vim_panels.py` (árbol que no busca al escribir, búsqueda con `n`/`N`, borde y cabecera del panel enfocado sin mover posiciones, contraste real en pantalla, saltos `alt+h/j/k/l`, cuadrículas, modo normal intacto, ocultar y mostrar con clic, menú y persistencia). Salida con pendientes y `theme.toml` roto: `test_tui_session_restore.py`; `alt+R` bajo tmux: `test_tui_terminal_keys.py`.
- P5: `test_tui_grid_edit.py` (conversión por tipo, clave completa, ChangeSet con clave original; editar y Submit con clics reales, Esc y NULL, solo lectura por clave, vista y `read_only`, valor inválido, confirmación escribiendo el nombre, rollback que conserva pendientes, descartar al recargar, insertar y borrar). La `FakeSession` suma `preview_edits`, `apply_edits`, `edit_error`, `edit_forced` y `edit_gate`.
- P1, P4 y P2c: `test_tui_tree_search.py` (coincidencia con acentos y ß, `lxus`, resaltado, expansión y Esc, flechas y Enter, botones por clic), `test_tui_tabs.py` (etiqueta, contraste en los temas, modificada, cierre por clic, `ctrl+alt+left/right`, desborde) y `test_tui_notifications.py` (modos, 200 y no leídos, `theme.toml`, aviso de una línea, centro con clics).
- Fase 7.3: `test_tui_layout.py` (geometría pura 60x20..200x60, ida y vuelta y corrupción de `layout.toml`, arrastre con ratón, teclado, sabotajes), `test_tui_load_queue.py` (nunca dos cargas, `SessionBusy` se reintenta), `test_tui_tree.py` (grupos, perezoso, filtro, rama, sesión estricta), `test_tui_data_panel.py` (una pestaña por tabla, WHERE/ORDER BY, offsets, botones con `pilot.click` real, posiciones estables al enfocar, aislamiento del panel de resultados, guardia), `test_tui_table_menu.py` (todo ítem alcanzable por clic y teclado, DDL, propiedades, peligro) y el eval `test_tui_layout_eval.py` (10 caminatas aleatorias con invariantes). La `FakeSession` ofrece `strict_busy`, `busy_for`, `table_info`, `select_table_sql` y compañía. `test_tui_pg_tree.py` cubre el árbol de PostgreSQL (con sabotaje y propiedad aleatoria), los modales de peligro, los avisos de cancelación y las vistas del autocompletado. Aislamiento: `conftest.py` apunta `HOME`, `XDG_STATE_HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME` y `XDG_CACHE_HOME` a un directorio temporal en CADA prueba (`_home_aislado`) y una fixture de sesión (`real_home_baseline`, `home_guard.py`) compara, solo leyendo, `~/.local/state/tdb`, `~/.local/share/tdb`, `~/.config/tdb` y `~/tdb-exports` antes y después: cualquier cambio falla la sesión (`test_tui_isolation.py`). Antes, `test_tui_design.py` construía `TdbApp` sin `history_store` y creaba `~/.local/share/tdb/history.sqlite` en el home real.
- Texto del servidor: `tests/test_tui_server_text.py` (orden y suma exactos, `str` plano en INSERT y claves, solo lectura, pendientes y Pilot en datos y resultados sin llamar a `nested()`); `tests/test_tui_structure.py` impide que un mixin de la app tape un método de otro. Eval con PostgreSQL real: `scripts/evals/e2e/test_tui_server_text_eval.py` (`-k tui_flows_server_text`).
- P2/P2b/P2c: `tests/test_tui_marks.py` (núcleo puro: tiempos, ajuste por edición con propiedad aleatoria, estados por sentencia, actividad, política de avisos, iconos de 1 celda y contraste en los 4 temas) y `tests/test_tui_exec_feedback.py` (Pilot: propiedad resaltado = `plan(CURSOR)` con el parser real, retardo y cero `plan()`, spinner y contador en la línea correcta con ejecución sostenida, ✓/✗/⊘/⚠/🛡, script de 3 sentencias, persistencia y borrado al editar, confirmación declinada y bloqueo sin `run`, barra de actividad, tope de 3 avisos, alturas estables, clics reales). La `FakeSession` suma `hold_at` (sostiene una sentencia ya iniciada hasta `release`), `real_parse` (usa `statements_for` real) y `zero_on`. El eval añade comprobaciones puras con 5 sabotajes y 8 escenarios con Pilot (incluido el resalte por el camino real de la app y el tope de avisos) con 8 sabotajes de UI: cada sabotaje debe hacer fallar su comprobación con un `False` limpio (una excepción no cuenta como detectado).
- Texto literal: `test_tui_literal_cells.py` (marcado, secuencias ESC/OSC, controles, bidi y alias hostiles en resultados, panel de datos, modo ascii, historial, selectores, árbol, gestor, tooltips, marcas y avisos; afirma que se ve literal, que no sale ningún control ni acción y que se copia el valor real). Eval real, un caso por motor: `scripts/evals/e2e/test_tui_literal_cells_eval.py` (`scripts/evals/run_evals.sh --all --only e2e -- -k literal_cells`; sin `--all` el filtro se cruza con el humo y no selecciona nada).
- En la puerta el eval se parte en secciones (`tests/test_tui_evals.py`) para respetar el límite de 2 s por prueba.

## Límites

- El campo de edición de celda (`Input`, una línea) no dibuja los marcadores: un valor con saltos se ve junto, aunque se conserva entero.
- Fuera de las cuadrículas los controles se quitan sin marcador (dos nombres que solo difieran en uno se ven iguales) y el árbol muestra solo la primera línea de un nombre con saltos.
- Un color de ambiente saturado se lleva al acento más cercano: dos ambientes con colores parecidos (`#ff0000` y `#cc2222`) se ven iguales. Con `harmonize = false` se conservan.
- El recorte con `…` y el tooltip dependen de atributos privados de `Tree` (`_tree_lines_cached`, `_get_guide_width`); el tooltip es del árbol y sigue al nodo resaltado (teclado o clic), no al ratón sobre cada fila, y su condición de «no cabe» es aproximada.

- Una ejecución a la vez en toda la app; una sesión por conexión.
- Gestor de conexiones: sin `tdb_session.store_password` la contraseña del proxy no se guarda y la de la conexión solo se escribe al conectar (y no reemplaza una válida); cancelar el formulario no pide confirmar aunque haya cambios; ambiente y política se escriben en dos archivos seguidos (si falla el segundo queda una política sin ambiente, inofensiva); la lista del gestor no se repinta si otra instancia cambia el archivo hasta recargar.
- «N filas de tabla» (carga de datos) también es rutinario (`routine=True`): extensión deliberada de «N filas cargadas».
- Con una ejecución en curso la barra de estado omite el estado de sesión y `ejecutando i/total` (los dice la barra de actividad) y recorta la actividad antes que el ambiente o SOLO LECTURA (a 80 columnas queda `⠼ 0:07`).
- Marcas: no se restauran al reabrir (el salto entre ellas es `alt+n`/`alt+p`). 🛡 mide 1 celda según Rich; algunas terminales lo dibujan de 2.
- Ordenar, copiar y exportar «lo cargado» operan sobre las filas cargadas (páginas pedidas con `f8`); para todo el resultado usa «Exportar todo».
- El filtro de resultados llega en una fase posterior.
- El panel de datos no ordena por clic en el encabezado (la tui no cita identificadores para armar un `ORDER BY`): escribe el orden en el campo. «Exportar lo cargado» (`f2`/`f3`) sigue operando sobre los resultados del editor.
- Las pestañas de datos y sus cambios pendientes se restauran sin cargar (ver «Recordar la sesión»); en producción los pendientes no se guardan. Desconectar, eliminar la conexión o la tabla y cambiar de base en PostgreSQL cierran sus pestañas sin preguntar por los pendientes.
- Los bordes de panel gastan 2 filas y 2 columnas en árbol, resultados y datos: en 60x20 quedan pocas filas útiles (ocultar el árbol ayuda).
- Las vistas solo se agrupan si la sesión ofrece `list_views`; sin ella, todo cae en `tables`. Sin `list_schemas` el árbol de PostgreSQL muestra solo `public`.
- PostgreSQL: el autocompletado de tablas sigue pidiendo `list_tables(None)` (esquema `public`); los esquemas no públicos no se sugieren.
- El buscador del árbol solo mira lo cargado (el botón `Cargar` trae la base activa) y no oculta conexiones ni bases sin coincidencias, solo las colapsa.
- El subrayado del ambiente en las pestañas de editor escribe el estilo en línea del componente `underline--bar` de Textual (atributo privado `_component_styles`); si una versión de Textual lo cambia, el subrayado vuelve al color primario sin romper nada.
- `secrets` se pasa como `None` a la fábrica: la sesión real resuelve el keyring. `recorder` solo se pasa si hay historial.
- Clic derecho bajo tmux exige `set -g mouse on`.
- `ChoiceModal` (sobrescribir, desconectar, salir) conserva el foco inicial en «No»: Enter nunca confirma por accidente, por eso su botón primario no nace enfocado.
- Contraste: se mide en los modales y la pantalla principal; los bordes, las guías del árbol y el resto de decoración quedan fuera de esa medición (las cabeceras de panel y los iconos del árbol se miden en `test_tui_vim_panels.py`). El texto atenuado de los botones de color (primario, peligro) usa cursiva en lugar de atenuado.
- `theme.toml` se lee con `tomllib` en la propia tui (`tdb_config` no tiene lector): conviene moverlo a `tdb_config` junto a `keymap.toml`.
