<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Guía de uso de topodb: instalación, conexiones, árbol, datos, ejecución, políticas, atajos y solución de problemas. -->
# Guía de uso

Las teclas de esta guía salen de `KEYMAP` (`services/tui/src/tdb_tui/keymap.py`). `f1` dentro de la tui muestra siempre las teclas efectivas, con tus cambios de `keymap.toml` aplicados.

## Contenido

1. [Instalar y primer uso](#instalar-y-primer-uso)
2. [Dónde guarda cosas](#dónde-guarda-cosas)
3. [Gestor de conexiones](#gestor-de-conexiones)
4. [El árbol](#el-árbol)
5. [Panel de datos de tabla](#panel-de-datos-de-tabla)
6. [Grid editable](#grid-editable)
7. [Ejecutar consultas](#ejecutar-consultas)
8. [Avisos y centro de notificaciones](#avisos-y-centro-de-notificaciones)
9. [Modo vim](#modo-vim)
10. [Historial, EXPLAIN, exportar y comparar esquemas](#historial-explain-exportar-y-comparar-esquemas)
11. [Pestañas, divisores y diseño](#pestañas-divisores-y-diseño)
12. [Restaurar la sesión](#restaurar-la-sesión)
13. [Tema](#tema)
14. [Políticas](#políticas)
15. [TLS, authSource y túneles](#tls-authsource-y-túneles)
16. [MongoDB](#mongodb)
17. [Atajos](#atajos)
18. [Solución de problemas](#solución-de-problemas)
19. [Pruebas y desarrollo](#pruebas-y-desarrollo)

## Instalar y primer uso

Requiere Python 3.12 o superior y `ssh` en el PATH.

```sh
uv tool install .            # o: pipx install .
topodb --help
```

Comandos instalados:

| Comando | Para qué |
|---|---|
| `topodb` | La tui. Opciones: `--config-dir DIR`, `--export-dir DIR`, `--probe-keys` (muestra los bytes de cada tecla y sale con `q`). |
| `topodb-import` | Importa conexiones de DataGrip. Opciones: `--idea-dir`, `--ssh-configs`, `--local-file`, `--config-dir`, `--apply`, `--merge`, `--no-policies`, `--json`. |

Desde el repositorio, sin instalar: `./services/tui/run.sh` (acepta las mismas opciones que `topodb`).

Primer uso, dos caminos:

1. **Importar de DataGrip.** `topodb-import --idea-dir ~/DataGripProjects/<proyecto>/.idea` hace un ensayo en seco y muestra qué escribiría. Con `--apply` escribe `connections.toml` y `policies.toml` en `~/.config/tdb` y deja copia `.bak`; no sobrescribe un archivo existente sin `--merge`. Lee `dataSources.xml`, `dataSources.local.xml` y `sshConfigs.xml`. Las contraseñas de DataGrip no se leen: topodb las pide la primera vez que conectas.
2. **Crear a mano.** Arranca `topodb`, pulsa `alt+c` y usa «Nueva conexión».

Luego `topodb`, Enter sobre una conexión del árbol, escribe la contraseña (marca «Recordar en el llavero» para no repetirla) y `f5` para ejecutar.

Las contraseñas viven en el llavero del sistema (Secret Service en Linux, Keychain en Mac), nunca en archivos ni en logs.

## Dónde guarda cosas

El comando se llama `topodb`, pero las rutas conservan el nombre `tdb`.

| Ruta | Contenido |
|---|---|
| `~/.config/tdb` (o `$TDB_CONFIG_DIR`, o `$XDG_CONFIG_HOME/tdb`) | Configuración. Directorio 0700, archivos 0600. |
| `~/.config/tdb/connections.toml` | Ambientes y conexiones (host, puerto, usuario, túnel, TLS). Sin contraseñas. |
| `~/.config/tdb/policies.toml` | Qué hace el guardia por ambiente. |
| `~/.config/tdb/keymap.toml` | Atajos propios (opcional). |
| `~/.config/tdb/theme.toml` | Tema, iconos, avisos, colores de ambiente, modo del editor y restauración (opcional). |
| `~/.local/share/tdb/history.sqlite` (o `$TDB_DATA_DIR`, `$XDG_DATA_HOME/tdb`) | Historial. |
| `~/.local/state/tdb/layout.toml` (o `$XDG_STATE_HOME/tdb`) | Tamaño de los divisores. |
| `~/.local/state/tdb/session.toml` (o `$XDG_STATE_HOME/tdb`) | Sesión a [restaurar](#restaurar-la-sesión): árbol, consolas (con su texto), pestañas de datos y cambios pendientes. 0600. |
| `~/tdb-exports` (o `--export-dir`) | Exportaciones, 0600, nunca sobrescribe: añade `-1`, `-2`. |

Formato de cada archivo: `services/config/README.md`. Ejemplo mínimo: `services/tui/README.md`.

Si un archivo es inválido, la tui muestra archivo, línea, campo y mensaje (sin traceback). Corrige y usa `ctrl+p` > «Recargar configuración», que relee conexiones, políticas, atajos y tema sin reiniciar.

## Gestor de conexiones

`alt+c`, la paleta (`ctrl+p`: «Gestor de conexiones», «Nueva conexión», «Editar conexión», «Ambientes y políticas») o clic derecho en el árbol (conexión, carpeta o zona vacía).

**Pantalla del gestor.** Árbol de carpetas y conexiones a la izquierda (punto con el color del ambiente), resumen sin secretos a la derecha. Botones: Nueva conexión, Editar, Duplicar, Eliminar, Mover… (carpeta), Renombrar carpeta (incluye subcarpetas), Ambientes… e Importar DataGrip….

**Importar de DataGrip desde el gestor.** El botón, la paleta («Importar de DataGrip») o el clic derecho en la zona vacía del árbol abren un modal. Escribe la carpeta `.idea` (acepta `~`) y pulsa «Ensayo»: muestra conexiones, grupos, túneles, nuevas frente a existentes, omitidas y avisos, sin escribir nada. «Aplicar» se habilita cuando hay conexiones nuevas, pide confirmar, agrega solo esas (con copia `.bak`) y recarga configuración y árbol. No importa contraseñas. Si `policies.toml` ya existe y faltan políticas para ambientes nuevos, el ensayo las lista y «Aplicar» queda deshabilitado: créalas en «Ambientes…» y repite el ensayo. El comando `topodb-import` sigue disponible.

**Formulario por pestañas.**

| Pestaña | Campos |
|---|---|
| General | Nombre, carpeta, motor (propone 3306, 5432 o 27017), host, puerto, usuario, base, ambiente y contraseña. |
| Túnel | Ninguno, SSH (host, puerto, usuario, llave, salto; IPv6 entre corchetes) o proxy SOCKS5 (host, puerto 1080 por defecto, usuario y contraseña opcionales). |
| Seguridad | Ambiente, política y sus reglas. `read_only` solo se muestra: sale de la política. |
| Avanzado | TLS (`disabled`, `required`, `verify_ca`, `verify_full`, con rutas de CA y certificado de cliente) y `authSource` (solo MongoDB). |

Los errores salen bajo cada campo, en vivo. `Guardar` con errores no escribe: salta a la primera pestaña con error.

- **Probar conexión.** Botón con spinner. Muestra versión, latencia y el cifrado (`—` si no hay), o el motivo del fallo. No guarda nada. Con el campo de contraseña vacío en una edición usa la del llavero.
- **Contraseña.** Campo enmascarado y dos casillas excluyentes: «Recordar en el llavero» y «Pedir siempre» (olvida la guardada). En edición, el campo vacío no cambia nada. La del proxy SOCKS5 se guarda aparte (`tdb/<id>-proxy`). Si el servidor rechaza una contraseña guardada (rotada), topodb la pide de nuevo y reemplaza la guardada solo si la nueva funciona.
- **Guardar.** Escribe con copia `.bak` en la primera escritura de cada proceso (`connections.toml.bak`, o `.bak.1`, `.bak.2`… si ya existía; nunca sobrescribe una copia). Si el archivo cambió fuera de la tui, no escribe: ofrece recargar y conserva lo tecleado.
- **Sesión abierta.** Cambiar motor, host, puerto, usuario, túnel, TLS, `authSource` o ambiente pide «Guardar y reconectar». Con transacción abierta o una ejecución en curso se bloquea con un aviso.
- **Duplicar.** Pide nombre, no copia la contraseña.
- **Eliminar.** Confirma y avisa de sesión abierta, transacción, consolas abiertas y contraseña guardada (casilla para borrarla). En producción hay que escribir el nombre exacto.
- **Ambientes y políticas.** Nombre, color (hex o nombre), política y plantilla (`open`, `strict`, `read_only`). Un ambiente nuevo parte de `strict`. Una política más laxa que el piso seguro, o reescribir una que usan otros ambientes, pide confirmar. Las sesiones abiertas conservan la política anterior hasta reconectar.

## El árbol

Conexión > bases > `tables (N)` y `views (N)` > tabla > `columns`, `keys`, `indexes`. En PostgreSQL hay un nivel de esquemas entre la base y las tablas. Todo se carga al expandir, con «cargando…» en el nodo. Las columnas muestran el tipo y un icono de llave primaria o foránea. `Right` expande, `Left` contrae o sube al padre.

| Gesto | Efecto |
|---|---|
| `Enter` o doble clic en una conexión | Abre la sesión (pide contraseña si hace falta). |
| `Enter` o doble clic en tabla o vista | Abre su panel de datos. |
| Clic simple | Solo mueve el cursor. |
| Clic derecho | Menú contextual del nodo. |
| `f4` o clic en la base de la barra sobre el editor | Cambiar la base activa. |
| `ctrl+b`, o el icono `⇤` de su cabecera | Mostrar u ocultar la barra lateral. Oculta queda una tira con `⇥`: clic (o `Enter` con el foco en ella) la muestra. |

**Marcadores.** Siguen al editor activo:

| Dónde | Marca |
|---|---|
| Conexión | `○` sin sesión, `●` conectada, `◉` (en negrita) la que usa el editor activo. |
| Base (MySQL, MariaDB, MongoDB) | `●` y negrita en la que está en uso; las demás, solo el nombre. |
| Base (PostgreSQL) | `●` la activa de la sesión, `○` las demás; en negrita la que está en uso. |

**Buscar.** Con el foco en el árbol, escribe una letra, `/` o `ctrl+f`. Sin distinguir mayúsculas ni acentos; resalta la coincidencia, expande los padres y colapsa el resto; cada grupo muestra `tables (1/12)` y una línea dice «N de M».

| Tecla | Efecto |
|---|---|
| `alt+m` (o el botón de modo) | Cicla el modo: `auto` (subcadena y, si nada coincide, difuso: `lxus` encuentra `llx_user`), `subcad.`, `difuso`. |
| flechas arriba y abajo | Recorren las coincidencias sin salir del campo. |
| `Enter` | Abre los datos de la tabla actual. |
| `alt+l` (o el botón `Cargar`) | Carga la base activa para buscar en ella (en PostgreSQL, sus esquemas, hasta 15). |
| `Esc` | Limpia y restaura la expansión previa. |

Solo busca en lo ya cargado.

**Menú de clic derecho** (también con flechas, `Enter`, `Esc`, `→` y `←` para submenús, o la letra subrayada):

| Zona | Ítems |
|---|---|
| Conexión | Conectar, Desconectar, Reconectar, Nueva consola, Recargar, Editar…, Duplicar…, Eliminar…, Nueva conexión…, Olvidar contraseña guardada, Copiar nombre. |
| Carpeta | Abrir, Nueva conexión aquí…, Renombrar carpeta…, Copiar nombre. |
| Zona vacía | Nueva conexión…, Gestor de conexiones…, Ambientes y políticas…, Importar de DataGrip…. |
| Base | Abrir, Hacer activa, Nueva consola, Recargar, Copiar nombre. |
| Tabla o vista | Abrir datos, `SELECT * ... LIMIT 100` en nueva consola, Contar filas, Ver DDL, Copiar (nombre, calificado, SELECT), Exportar datos…, Recargar, Propiedades, y bajo «Peligroso»: Vaciar (TRUNCATE) y Eliminar (DROP). |
| Editor | Cortar, Copiar, Pegar, Seleccionar todo, Ejecutar, Ejecutar todo, Explain, Explain Analyze, Historial, Exportar. |
| Resultados | Copiar celda, fila, columna, Copiar (formato por defecto), Copiar como, Copiar suma, Cambiar formato de copia…, Ordenar, Siguiente página, Exportar. |

Vaciar y Eliminar piden primero un modal propio (botón rojo, foco en Cancelar) y luego pasan por el guardia, que puede pedir otra confirmación o bloquear.

## Panel de datos de tabla

`Enter` o doble clic sobre una tabla o vista abre una pestaña a la derecha del editor (`base.tabla [conexión]`, en el color del ambiente; si ya estaba abierta, la reutiliza).

- **Filtros.** Campos `WHERE` y `ORDER BY`; `Enter` aplica (la palabra clave es opcional). Deben ser una sola sentencia `SELECT`: si no, se rechaza sin ejecutar.
- **Paginación.** `◂ Ant.` y `Sig. ▸`, o `alt+left` y `alt+right`. El tamaño de página cicla 100, 200, 500 y 1000. La línea de estado dice `filas 201-400 | pág 2 | 200 por página`.
- **Otros botones.** `Recargar` (`alt+r`), `Copiar celda`, `Copiar fila` y `Exportar…` (todo el contenido con tus filtros, sin tope).
- **Ocultar o mostrar el panel:** `ctrl+shift+b` o `alt+d`. Cerrar la pestaña: `ctrl+w` con el foco en el panel, la `×` o el menú de celdas.
- **Menú de celda** (clic derecho): Editar, Poner NULL, Deshacer cambio, Borrar fila, Duplicar fila como nueva (con clave), y siempre Copiar celda, fila o columna, Recargar, páginas y Exportar.

Todo SQL del panel pasa por el mismo guardia que el editor. Ordenar por clic en el encabezado no está disponible aquí: escribe el orden en `ORDER BY`.

### Cómo se ven los valores

Vale para los resultados del editor y para la cuadrícula de una tabla. Lo que está guardado se muestra tal cual: corchetes como `[bold]` o `[/]` y códigos como `:smile:` son texto, nunca formato ni acciones.

Los caracteres que no se ven salen como marcas atenuadas:

| En el dato | Se ve | Con `icons = "ascii"` |
|---|---|---|
| Salto de línea | `↵` | `\n` |
| Tabulador | `⇥` | `\t` |
| Retorno de carro | `␍` | `\r` |
| Otros controles (ESC, BEL, NUL...) | `␛`, `␇`, `␀`, `␡` | `\x1b`, `\x07`, `\x00`, `\x7f` |
| Controles C1, marcas de dirección (bidi) y separadores Unicode | `<U+202E>` | `\u202e` |

Un `\n` escrito en el dato (barra y letra) sale como texto normal, sin atenuar: así se distingue de un salto de línea real. Acentos, japonés (incluido su espacio ancho), emoji y espacios duros se ven intactos. Una celda muestra hasta 200 caracteres y termina en `…`.

En PostgreSQL, `json`, `jsonb` y los arreglos se ven, se copian y se insertan como los escribe el servidor: `{"a": 1}`, `{x,NULL,"a,b"}`, con todos sus decimales. Una cadena `jsonb` lleva comillas (`"abc"`) y un `null` de JSON se ve `null`, distinto del NULL de la base. Una columna `json` conserva sus espacios y saltos. Esas celdas son de solo lectura (las que están en NULL se editan como las demás). En una selección, un `jsonb` que es un número ordena, suma y promedia como número. Los arreglos de tipos creados por ti (enums y dominios) siguen siendo texto editable. MySQL y MongoDB no cambian.

Es solo la vista: copiar, exportar, ordenar, filtrar y editar usan el valor real. El campo de edición es de una línea y no dibuja las marcas: un valor con saltos se ve junto en él, pero se conserva entero y, si lo confirmas sin cambiarlo, no queda ningún cambio pendiente.

Fuera de las cuadrículas (árbol, editor, pestañas, avisos y ventanas) los controles simplemente no se dibujan: ningún dato puede mandar órdenes a la terminal.

## Grid editable

La pestaña de datos se edita como en DataGrip. Todo cambio es local hasta `Submit`.

**Cuándo se puede editar.** Solo con clave primaria (o única con todas sus columnas NOT NULL) completa entre las columnas mostradas. Queda de solo lectura, y la barra de edición dice el motivo, si:

- no hay clave: «Sin clave primaria: solo lectura»;
- es una vista: «Vista: solo lectura»;
- el ambiente es `read_only` (política o sesión): «Ambiente de solo lectura».

Los resultados de consultas manuales nunca se editan.

| Acción | Tecla |
|---|---|
| Editar celda | `f2`, `Enter` o doble clic (con el foco en la cuadrícula) |
| Confirmar / cancelar el campo | `Enter` / `Esc` |
| Poner NULL | `ctrl+0` o `alt+0` |
| `Submit` (enviar) | `ctrl+s` |
| `Revert` (descartar) | `ctrl+z` |
| `+` / `−` en la barra | Fila nueva al final / marcar fila para borrar (otra vez la desmarca) |

Las celdas con cambio y las filas nuevas salen en color de aviso; las filas marcadas para borrar, tachadas. La pestaña lleva `●` mientras haya cambios pendientes.

**Submit.** Siempre muestra una vista previa con el SQL y el número de cambios (foco en Cancelar). Solo `Enviar` aplica. Si el guardia exige confirmación (con `confirm_typing_name`, hay que escribir el nombre exacto), la pide y reintenta el mismo conjunto de cambios. Si algo falla (rollback, conexión perdida, plan rechazado), los pendientes se conservan. Recargar, cambiar de página, aplicar filtros o cerrar la pestaña con pendientes piden confirmación.

**Cancelar el envío.** `esc` mientras se aplican los cambios cancela en el servidor, que hace rollback: «Ediciones canceladas, nada se aplicó. Los cambios siguen pendientes.» Si el envío ya terminó, no hace nada. Cerrar la vista previa o la confirmación tampoco los descarta.

**Pendientes que sobreviven al reinicio.** Se guardan en `session.toml` (0600, los valores nuevos en claro). Al reabrir, la pestaña queda en «Cargar datos»; al cargarla se reaplican con el aviso «N cambios pendientes recuperados en …». Se descartan, con aviso, los de filas que ya no aparecen en la página cargada, con clave repetida o cuyo valor original cambió, y todos si la tabla dejó de ser editable. **No se guardan** en ambientes de producción, con `restore = false` ni cuando un valor no se puede guardar sin perder su tipo; en esos casos salir (`ctrl+q`) pide confirmar antes de perderlos. Cerrar una pestaña restaurada antes de cargarla también pregunta.

Límites: no hay edición por lotes ni de columnas de otra tabla (JOIN).

Si una acción va a cerrar una pestaña con cambios pendientes (cerrarla, desconectar, vaciar o eliminar la tabla, cambiar de base en PostgreSQL, editar o borrar la conexión), topodb pregunta antes. Declinar no hace nada.

## Seleccionar y copiar

Vale en los resultados del editor y en la cuadrícula de una tabla. La primera columna numera las filas.

| Gesto | Selección |
|---|---|
| Arrastrar con el ratón, o `shift`+flechas, o `shift`+clic | Un bloque de celdas. |
| Clic en el número de fila (`shift` para extender) | Filas completas. |
| `alt`+clic en un encabezado (`shift` para extender) | Columnas completas (el clic simple sigue ordenando). |
| `ctrl+a` | Todo lo cargado. |
| `ctrl`+clic en una celda o en un número de fila | Suma ese bloque a la selección (no contiguos, hasta 50); sobre uno ya seleccionado, lo quita. |
| Modo vim: `v` o `ctrl+v` bloque, `V` filas; `h j k l` extienden, `y` copia | Igual que arriba. |
| `esc`, un clic o moverse sin `shift` | Quita la selección. |

La barra dice «selección: 7 filas × 6 columnas» (o «3 bloques · 12 celdas») y, si hay números, suma, promedio, mínimo y máximo. Enteros y decimales suman sin perder precisión; NULL, booleanos y texto no cuentan. Clic derecho > «Copiar suma» copia el número completo.

Con varios bloques solo se copia si forman una tabla: mismas columnas (se apilan sus filas) o mismas filas (se juntan sus columnas).

En la cuadrícula de una tabla editable, clic derecho > «Poner NULL en la selección» y «Borrar filas seleccionadas» dejan los cambios pendientes: nada llega al servidor hasta `Submit`. Las columnas que no admiten NULL, las celdas de solo lectura y las filas borradas se saltan y se avisa cuántas y por qué; borrar marca (no alterna) y descarta las filas nuevas sin enviar. Un envío admite 5000 filas con cambios.

«Filtrar por selección» toma celdas de **una** columna, pide a la sesión la condición (valores del servidor, sin repetir; NULL como `IS NULL`; en MongoDB `$in`), la combina con el `WHERE` que hubiera y recarga la tabla. En `FLOAT` de MySQL y MariaDB compara el número que se ve; también filtra `JSON` y `BIT` (MySQL, MariaDB) y `json`, `jsonb` y `bytea` (PostgreSQL). Cuando no puede comparar fielmente lo dice y no filtra: intervalos y arreglos de PostgreSQL, columnas `BINARY`, `VARBINARY` y `BLOB`, textos con forma `0x…` y documentos anidados de MongoDB. `ctrl+c` copia la selección (o la celda, sin encabezado, si no hay selección) con el **formato por defecto**; `c` y `C` siguen copiando la celda y la fila como texto.

El formato se elige con el botón `CSV ▾` de cada cuadrícula o con clic derecho > «Cambiar formato de copia…», y se guarda en `theme.toml`:

```toml
[copy]
format = "csv"    # csv, tsv, json, ndjson, markdown o insert
headers = true    # encabezados en CSV y TSV
null = ""         # texto de NULL en CSV, TSV y Markdown
```

Clic derecho > «Copiar como» copia con otro formato sin cambiar el predeterminado: la selección o, si no hay, todo lo cargado.

- En CSV y TSV un texto que empieza con `=`, `+`, `-`, `@`, tabulador o retorno lleva una comilla delante, para que una hoja de cálculo no lo ejecute como fórmula.
- **INSERT** lo genera la sesión (el mismo citado de la vista previa de cambios), así que la conexión debe estar abierta. En los resultados de una consulta no hay tabla: sale `mi_tabla` y hay que reemplazarlo. Fechas, decimales y valores anidados van como texto (en PostgreSQL, `json` y arreglos con el literal del servidor); en MongoDB eso incluye `ObjectId`.
- En PostgreSQL, copiar como JSON o NDJSON deja los `json` y arreglos anidados; CSV, TSV y Markdown llevan el texto del servidor (`{1,2}`).
- Solo se copia lo cargado; si quedan páginas, se avisa. Tope: 100 000 celdas o 5 MB (para más, `Exportar`).
- Lo copiado no se guarda en el historial ni en los registros.
- En kitty `shift`+clic lo usa la terminal para su propia selección: usa arrastrar o `shift`+flechas.

## Ejecutar consultas

| Tecla | Efecto |
|---|---|
| `f5`, `ctrl+e`, `ctrl+enter`, `super+enter` (cmd+enter) | Ejecuta la selección o la sentencia bajo el cursor. |
| `f6` | Ejecuta todo el script. |
| `esc` | Cancela la ejecución en curso (cancela en el servidor). |
| Clic en `▶ Ejecutar` / `■ Detener` (barra sobre el editor) | Lo mismo que `f5` y que `esc`; el rótulo dice cuál toca. |
| `f8` | Trae la página siguiente de resultados. |
| `ctrl+space` o `ctrl+@` | Autocompletar (también automático tras `.` o 2 caracteres). |
| `ctrl+/` (`ctrl+_`, `ctrl+shift+7`) o clic derecho > «Comentar o descomentar» | Comenta o descomenta la línea o las líneas seleccionadas. |
| `ctrl+r`, `alt+shift+r` | Reconectar. En [modo vim](#modo-vim), con el foco en el editor, `ctrl+r` es rehacer. |
| `alt+v` | Alternar editor vim/normal. |

`f5` y `ctrl+e` llegan en cualquier terminal. `ctrl+enter` y `cmd+enter` dependen de la terminal: en kitty hace falta un `map` (ver [docs/terminal.md](terminal.md)).

**Qué sentencia corre.** Con texto seleccionado, todas las sentencias de la selección. Sin selección, la sentencia que contiene el cursor; si el cursor está entre sentencias o tras el último `;`, la anterior más cercana. Con sesión abierta, la barra de estado dice «Ejecutará: línea N» o «líneas N-M». El fondo sutil sobre esas líneas está apagado de fábrica: paleta > «Resaltar la sentencia a ejecutar» (vale hasta salir).

**Comentar líneas.** `ctrl+/` usa `-- ` en SQL y `// ` en MongoDB, sobre la línea del cursor (que luego baja una) o sobre las líneas de la selección (si termina en la columna 0, esa última no cuenta). Si todas las líneas no vacías ya están comentadas, las descomenta; si no, comenta todas a la altura de la sangría mínima. Las líneas vacías no cambian. En MySQL, MariaDB y sin conexión, `--x` (sin espacio) no es un comentario: se comenta otra vez; en PostgreSQL sí lo es y se descomenta. `#` y `/* */` no se tocan. Se deshace de una vez (`ctrl+z`; en vim, `u`). En [modo vim](#modo-vim) funciona en Normal, Insert (sigues en Insert) y Visual (vuelve a Normal). La tecla llega distinta según la terminal: ver [terminal.md](terminal.md#comentar-con-ctrl).

**Base de cada consola.** Cada consola recuerda su base; la barra sobre el editor muestra la de la consola activa. Una consola nueva hereda la de la consola desde la que se abre (o la del nodo del árbol). Cambiarla (`f4`, clic en la base o «Hacer activa») afecta a la consola activa.

- **MySQL, MariaDB y MongoDB:** antes de ejecutar, topodb cambia la sesión a la base de esa consola si está en otra. Si no puede (sin permiso, transacción abierta), no ejecuta nada. Un `USE` dentro de un script cambia la base de esa consola. Si tras un `USE` no se puede saber en qué base quedó la sesión, la barra no muestra ninguna, topodb lo avisa y esa consola ejecuta donde esté la sesión hasta que elijas una.
- **PostgreSQL:** cambiar de base reconecta y cierra las pestañas de datos, así que no se hace solo: si la conexión está en otra base que la consola, topodb avisa y no ejecuta hasta que la cambies con `f4`.
- El autocompletado sugiere según la base en la que está la sesión, que coincide con la de la consola después de ejecutar o de cambiarla.

Si una ejecución termina mientras miras otra pestaña (de consola o de datos), su pestaña destella un instante.

**Marcas en el margen del editor**, una por sentencia, con el tiempo atenuado al final de la línea (`415 ms`, `3 s`, `1:07`):

| Marca | Significado |
|---|---|
| spinner | Ejecutando (tiempo en vivo) |
| ● | En cola |
| ⚠ | Esperando confirmación, advertencias del servidor, o `UPDATE`/`DELETE` que afectó 0 filas |
| ✓ | Correcta |
| ✗ | Error (el mensaje del servidor va al final de la línea) |
| ⊘ | Cancelada, o confirmación declinada |
| 🛡 | Bloqueada por el guardia (con la regla) |

**Varias sentencias en una línea.** El margen muestra el estado que más atención pide (✗, 🛡, ⚠ de advertencias o 0 filas, ⚠ de confirmación, ejecutando, en cola, cancelada, correcta, en ese orden) y tras el texto salen los tiempos de todas, `601 ms · 666 ms · 598 ms`; las que no tienen tiempo muestran su marca. Los detalles van después, numerados según la posición de la sentencia en la línea: `· 2) Table 'x' doesn't exist`. El tooltip del margen y `alt+i` las listan todas.

**Registro de la ejecución.** La pestaña «Mensajes» se llena en vivo, sentencia por sentencia, con la fecha y hora con milisegundos:

```
2026-11-30 09:05:07.042  ventas> UPDATE t SET a = 1
2026-11-30 09:05:07.643  [1/2] aviso: Warning 1265: Data truncated for column 'a' at row 1
2026-11-30 09:05:07.643  [1/2] completada en 601 ms · 3 filas afectadas
```

Un fallo dice `ERROR tras N ms` con el mensaje del servidor (o `cancelada tras N ms`), y al final sale el resumen del script. El código de un aviso aparece cuando el servidor lo entrega (MySQL y MariaDB). Una sentencia muy larga se recorta a 4000 caracteres, la sentencia se muestra con las contraseñas enmascaradas (mismas reglas que el historial) y los caracteres de control salen marcados. El mensaje del servidor solo se enmascara cuando repite la parte con la contraseña (`IDENTIFIED BY …`): si cita el valor suelto, se ve, igual que en la marca y su detalle. El registro empieza de cero en cada ejecución, guarda las últimas 20 000 líneas en memoria y no se escribe en disco.

Pasa el ratón por el margen para ver el detalle. La marca dura mientras no edites esa sentencia; cambiar de base, reconectar o desconectar borra las terminadas. Con `TDB_ICONS=ascii` se muestran como `v x ! - #`.

**Navegar entre marcas** (con el foco en el editor, también en modo vim):

| Tecla | Efecto |
|---|---|
| `alt+n` / `alt+p` | Siguiente / anterior sentencia con ✗ o ⚠ (cíclico). |
| `alt+i` | Detalle de las marcas de la línea (todas sus sentencias): estado, mensaje, advertencias, filas, tiempo, conexión y base, con «Copiar» (`c`); `↑`/`↓` desplazan. |

**Guardia.** Antes de enviar, cada sentencia se clasifica. Si exige confirmación, queda en ⚠ y se abre el modal con las sentencias y los riesgos; si el ambiente pide escribir el nombre, el botón sigue deshabilitado hasta que coincida exacto. Bloqueada: modal con la razón y no se envía nada.

**Barra de actividad** (al inicio de la barra de estado): spinner, conexión y base, sentencia abreviada, tiempo `m:ss` y `esc cancela`. Con varias tareas dice «N en curso». Pasados 3 s cambia a color de advertencia. También hay spinner en la pestaña que ejecuta y «Ejecutando… m:ss» en resultados. Solo corre una ejecución o exportación a la vez en toda la app.

**Base y transacciones.** La barra sobre el editor muestra conexión, ambiente, base (`base ▾`, `f4`) y `read_only` si aplica. La ejecución es autocommit; `begin`, `commit` y `rollback` están en la paleta. La paleta también tiene la política al fallar un script (parar, continuar, rollback).

### Migraciones idempotentes con PREPARE (MySQL y MariaDB)

Este patrón se puede ejecutar y el guardia lo juzga por lo que de verdad puede correr (aquí, `ddl`):

```sql
SET @c := (SELECT COUNT(*) FROM information_schema.columns
           WHERE table_schema = DATABASE() AND table_name = 'demo' AND column_name = 'x');
SET @s := IF(@c = 0, 'ALTER TABLE demo ADD COLUMN x double(24,8) DEFAULT NULL', 'DO 1');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;
```

**Corre el bloque completo**: `f6`, o selecciona al menos desde el `SET @s` hasta el `DEALLOCATE` (con el `SET @c` si aún no lo ejecutaste) y pulsa `f5`. Sin selección, con el cursor sobre `EXECUTE st` o `PREPARE st FROM @s`, solo va esa sentencia y queda bloqueada, porque no se sabe qué ejecutaría.

Se admite:

- `SET @v := 'texto'`, `IF(condición, 'a', 'b')` o `CASE ... ELSE 'z' END` con todas las ramas en comillas simples, **justo antes** de `PREPARE n FROM @v`; o `PREPARE n FROM 'texto'`.
- `EXECUTE n` (con `USING @a, ...` si hace falta) **justo después** del `PREPARE`.
- Condiciones solo con variables, números, comparaciones, `IS [NOT] NULL`, `AND`, `OR`, `XOR` y `NOT`.
- `DEALLOCATE PREPARE n`, `DROP PREPARE n` y `DO` con solo literales y operadores.

El guardia suma **todas las ramas**: si una es `DROP TABLE` y la política bloquea `drop`, se bloquea el script entero aunque la condición nunca la elija. En una política con `read_only = true` sigue bloqueado.

Sigue bloqueado (sale como sin clasificar): algo entre los eslabones; `CONCAT`, variables o columnas como texto; `ELSE` ausente o `NULL`; `SELECT @v := ...`; varias asignaciones en un `SET`; funciones o subconsultas en la condición; comillas dobles o barras invertidas dentro del texto (para una comilla usa `''`); comentarios `/*! */` o `/*+ */`; un `;` al final del texto preparado; gestión de usuarios y roles; dos `EXECUTE` seguidos; `EXECUTE IMMEDIATE`; `SET STATEMENT ... FOR` de MariaDB; y todo `PREPARE`, `EXECUTE` y `DO` de PostgreSQL.

Con «al fallar: continuar», si falla una sentencia de la que depende otra de la cadena (un `SET` o un `PREPARE`), la ejecución se detiene antes de enviar la dependiente: el servidor correría un valor o una sentencia anterior.

## Avisos y centro de notificaciones

Máximo 3 avisos visibles, de una línea, por defecto abajo a la derecha. De fábrica duran 2,5 s (info), 6 s (advertencia) y 10 s (error), salvo los que fijan su propio tiempo; los repetidos se fusionan (`×3`); los errores y bloqueos nunca se fusionan. Los avisos rutinarios («Ejecutando…», «N filas cargadas») no salen emergentes pero quedan en el registro.

`f10` (o clic en la insignia `☰ N` de la barra de estado) abre el centro: las últimas 200 con hora, severidad, conexión y texto completo. Dentro: filtros `a` (todo), `i`, `w` (avisos), `e` (errores), `c` copia las visibles, `x` limpia, `Esc` cierra. La insignia cuenta las no leídas y se pone roja si hay errores.

En `theme.toml`:

```toml
[notifications]
mode = "normal"             # quiet: solo avisos y errores | normal | verbose: todo
toast = true                # false: sin emergentes (queda el registro, el centro y la insignia)
position = "bottom-right"   # bottom-right | bottom-left | top-right | top-left
# timeout_info = 4          # opcionales, en segundos, de 1 a 60
# timeout_warning = 12
# timeout_error = 20
```

Los `timeout_*` son opcionales; el que escribas manda sobre el tiempo de fábrica y sobre el que fije cada aviso de esa severidad. `ctrl+p` > «Recargar configuración» aplica los cambios.

## Modo vim

El editor es **normal** (por defecto) o **vim**. `alt+v` (o paleta > «Alternar editor vim/normal») cambia todas las consolas sin tocar texto ni marcas, y se guarda en `theme.toml`:

```toml
[editor]
mode = "vim"   # "normal" (por defecto) o "vim"
```

Al alternar solo se reescribe esa clave. Si `theme.toml` es inválido, o usa la forma `editor = { mode = ... }`, el cambio vale solo para esa sesión y se avisa.

Abajo a la derecha, junto a `^p palette`, un indicador dice `NORMAL`, `INSERT`, `VISUAL`, `V-LINE`, `REPLACE` o `COMMAND`, con un color por modo y ancho fijo; en modo de editor normal no aparece. La línea `:`, `/` o `?`, el comando pendiente y la grabación de macros salen en el borde inferior del editor.

**Teclas que cambian** (con el foco en el editor):

| Tecla | En modo vim |
|---|---|
| `esc` | Vuelve a Normal o cancela el comando pendiente o Visual. Solo en Normal sin nada pendiente cancela la ejecución en curso. |
| `ctrl+r` | Normal: rehacer. Insert: pegar un registro. No reconecta. |
| `alt+shift+r` | Reconectar. Bajo tmux (`extended-keys on`, formato `xterm`) se lee como `alt+R` y no reconecta: ver [terminal.md](terminal.md#modo-vim-y-teclas-alt). |
| `ctrl+w` | Normal y Visual: cierra la pestaña sin preguntar. Insert y línea `:`: borra la palabra anterior. Replace: sin efecto. |
| `tab`, `shift+tab` | Normal y Visual: pasan el foco al siguiente o anterior. Insert: sangran (con sugerencias abiertas, `tab` y `enter` aceptan). |
| `ctrl+z`, `ctrl+y` | Sin efecto: usa `u` y `ctrl+r`. |
| `ctrl+v` | Normal y Visual: sin efecto. Insert: carácter literal (para pegar, usa el pegado de la terminal). |

Ejecutar (`f5`, `ctrl+e`, `ctrl+enter`, `f6`), EXPLAIN, historial, pestañas, `alt+n`/`alt+p`/`alt+i` y la paleta siguen igual.

**Comandos de `:`**

| Comando | Efecto |
|---|---|
| `:w` | Guarda la consola en `session.toml` (no crea un archivo `.sql`) y quita la marca de modificada. Avisa si no se pudo: producción sin `restore_production_text`, `restore = false` o fallo al escribir. |
| `:q` / `:q!` | Cierra la pestaña; `:q` pregunta si está modificada, `:q!` no. |
| `:wq`, `:x`, `ZZ` | Guarda y cierra; pregunta si no se pudo guardar. |
| `:run` | Ejecuta como `ctrl+enter`; desde Visual (`:'<,'>run`) ejecuta la selección. |

**Fuera del editor** (solo en modo vim):

| Panel con el foco | Teclas |
|---|---|
| Árbol | `j`/`k` bajar y subir, `h`/`l` colapsar y expandir, `enter`/`o` abrir, `gg`/`G`, `ctrl+d`/`ctrl+u`, contadores. Escribir no busca: usa `/` o `ctrl+f`, y `n`/`N` recorren. |
| Resultados | `h j k l`, `gg`/`G`, `0`/`$`, `ctrl+d`/`ctrl+u`, `y` copia la celda (`yy` la fila), `s` ordena. |
| Cuadrícula de datos | Mismos movimientos y copia; `i`/`a`/`enter` editan, `u` deshace la celda, `dd` marca o desmarca la fila para borrar, `o` inserta. Se envía con `ctrl+s`. |

Los saltos entre paneles (`alt+h/j/k/l`, ver [Atajos](#atajos)) valen en los dos modos.

**Límites.** No hay bloque visual, objetos de texto en Visual (`viw`), pegar en Visual, marcas (`m`, `'`) ni `:set`. El yank no va al portapapeles (selecciona y usa `ctrl+c`; no hay registro `"+`). Cada consola tiene sus registros, que se pierden al alternar de modo o al recargar su texto; una edición externa de más de 50 000 caracteres también reinicia deshacer y registros. El autocompletado solo existe en Insert. Tras comentar con `ctrl+/`, `.` no repite nada (tampoco el cambio anterior). La lista completa de teclas está en [vimedit](../services/vimedit/README.md#teclas-soportadas).

## Historial, EXPLAIN, exportar y comparar esquemas

**Historial (`f9`).** Cada intento (ejecutado, fallido, cancelado, bloqueado, declinado) queda en SQLite local con contraseñas y literales sensibles redactados. Búsqueda de texto completo, filtros por conexión, ambiente y resultado, y detalle de la sentencia. `Enter` en una fila o «Insertar en el editor» la escribe en el editor sin ejecutarla. También «Copiar sentencia» y «Limpiar historial» (con confirmación).

**Limpiar contraseñas de entradas antiguas.** La redacción se aplica al registrar. Para volver a redactar lo ya guardado, cierra tdb y ejecuta desde el repositorio `uv run python -m tdb_history` (solo cuenta) y luego `uv run python -m tdb_history --apply`. No deja copia de respaldo. Si una contraseña real estuvo guardada, cámbiala en el servidor. Detalle y límites en `services/history/README.md`.

**EXPLAIN (`f7`) y EXPLAIN ANALYZE (`shift+f7`).** Sobre la selección (una sentencia) o la del cursor; solo `SELECT`, `INSERT`, `UPDATE` y `DELETE`. ANALYZE avisa que **ejecuta** la sentencia y pasa por el guardia: un `DELETE` pide confirmación o se bloquea. El resultado va al panel de resultados.

**Exportar.**

| Tecla | Efecto |
|---|---|
| `f2` / `f3` | CSV / JSON de lo ya cargado (con el foco en la cuadrícula de datos, `f2` edita la celda). |
| `ctrl+shift+e` | Todo el resultado: re-ejecuta la sentencia con confirmación del guardia y escribe en streaming (memoria constante). Formatos csv, json y ndjson; pide ruta y confirma antes de sobrescribir. `Esc` cancela. |

En PostgreSQL, JSON y NDJSON escriben `json` y `jsonb` con sus decimales completos y los arreglos anidados; CSV lleva el texto del servidor, que es el que acepta `COPY`.

Los CSV protegen contra inyección de fórmulas (las celdas que empiezan con `=`, `+`, `-` o `@` llevan `'` delante). Los archivos son 0600.

**Comparar esquemas (`ctrl+shift+d`).** Elige dos conexiones abiertas del mismo motor (y base o esquema por lado; la misma conexión con dos bases sirve). Informe de solo lectura con resumen, copiar y exportar a `esquema-<fecha>.txt`. Nunca genera DDL. Motores distintos: error. Sin diferencias: «Sin diferencias».

**Contraseña guardada.** `ctrl+shift+f` (o «Olvidar contraseña guardada» en el menú de la conexión) la borra del llavero, con confirmación.

## Pestañas, divisores y diseño

| Tecla | Efecto |
|---|---|
| `ctrl+n` / `ctrl+w` | Nueva consola / cerrar pestaña |
| `ctrl+alt+←` / `ctrl+alt+→` | Pestaña anterior / siguiente (circular; en editores, o en las de datos con el foco en el panel) |
| `ctrl+alt+shift+←` / `ctrl+alt+shift+→` (o paleta > «Mover pestaña…») | Mover la pestaña a la izquierda o la derecha; la consola conserva texto, deshacer y marcas |

Las pestañas de editor se llaman `Consulta N [conexión]`, van pintadas con el color del ambiente y llevan icono, `●` si el texto cambió y `×`. La activa lleva subrayado en el color del ambiente. Las de datos usan `▦` (tabla) o `◫` (vista) y `●` mientras hay filtros sin aplicar. En producción o con política `read_only`, la barra de estado y el borde del editor toman el color del ambiente y dicen «SOLO LECTURA».

**Divisores.** Hay tres: barra lateral | zona central, editor | resultados y editor | panel de datos. Arrástralos con el ratón (también bajo tmux con `mouse on`). Con foco (clic o `tab`): flechas mueven 1 celda, `shift`+flechas 8, `Home` restaura ese divisor. «Restablecer diseño» en la paleta vuelve todo a fábrica. Los tamaños se guardan en `layout.toml` (estado); un archivo corrupto se ignora con una advertencia. Con pantallas chicas (60x20) los mínimos se reparten en proporción y ningún panel llega a 0.

## Restaurar la sesión

Al reabrir, topodb recupera lo que dejaste:

- **Árbol:** carpetas y nodos expandidos y el nodo seleccionado.
- **Consolas:** texto, cursor, conexión, base de cada una, orden, pestaña activa y las marcas de ejecución (sin los tiempos; solo de las sentencias cuyo texto sigue igual).
- **Centro de notificaciones:** los avisos anteriores vuelven como leídos.
- **Pestañas de datos:** tabla, base o esquema, `WHERE`, `ORDER BY`, página, tamaño, visibilidad del panel y los [cambios pendientes](#grid-editable).

Nada se conecta solo. Al ejecutar desde una consola restaurada, topodb conecta y ejecuta lo pedido; una pestaña de datos queda en «Cargar datos» hasta que la abras (clic, `Enter` o `Recargar`). Cada consola vuelve con su base (en PostgreSQL la conexión arranca en la de la consola activa). Lo que apunte a conexiones borradas se omite con un aviso.

Se guarda en `session.toml` tras 2 s sin cambios, al salir y al cerrar la terminal. El texto, las marcas (con sus mensajes del servidor) y los avisos van en claro (0600). De producción (política `read_only`, ambiente o política con «prod», o color rojo) no se guardan el texto ni las marcas salvo `restore_production_text = true`; con esa opción, **los mensajes y advertencias del servidor de esas marcas quedan en claro en `session.toml`** (pueden citar datos). Los avisos surgidos con una conexión de producción abierta o activa y los cambios pendientes de producción no se guardan nunca. Si quitas la opción, lo ya escrito sale del archivo en el siguiente guardado (cuando cambie algo de lo que se guarda); para borrarlo ya, usa «Olvidar estado guardado». En `theme.toml`, como claves sueltas antes de la primera tabla:

```toml
restore = false                  # no guarda ni restaura (no toca el archivo existente)
restore_production_text = true   # guarda también el texto y las marcas de producción
```

Paleta > «Olvidar estado guardado» borra el archivo y deja de guardar hasta reiniciar. Un `session.toml` ilegible se ignora con un aviso.

## Tema

Por defecto `catppuccin-mocha`. También `catppuccin-macchiato`, `catppuccin-frappe`, `catppuccin-latte` y cualquier tema registrado en Textual. `ctrl+p` > «Cambiar tema» abre un selector con vista previa en vivo (`Esc` restaura, `Enter` confirma y guarda).

El editor usa el fondo original de cada tema (en mocha, `#1e1e2e`, igual que en kitty o Neovim) y el árbol un tono más oscuro. Catppuccin, Dracula, Tokyo Night, Nord y Gruvbox resaltan el SQL con sus colores propios. `tokyo-night` es la variante «night»; la variante «moon» de Neovim no está incluida.

`~/.config/tdb/theme.toml` (opcional):

```toml
theme = "catppuccin-latte"
icons = "unicode"            # o "ascii", sin exigir Nerd Font
restore = true               # ver «Restaurar la sesión»
restore_production_text = false

[environments]
harmonize = true             # false: usa el color de connections.toml tal cual

[editor]
mode = "normal"              # o "vim"

[notifications]              # claves en «Avisos y centro de notificaciones»
mode = "normal"
position = "bottom-right"
```

**Color de ambiente.** Con `harmonize = true` (de fábrica) el color de cada ambiente se adapta al tema: los saturados o cercanos a un acento toman ese acento y el resto se mezcla con el fondo, así que dos rojos parecidos pueden verse iguales. Con `false` se usa el color configurado (el contraste del texto se sigue ajustando). Los temas ANSI no cambian.

`TDB_ICONS=ascii` manda sobre `icons`. Un archivo inválido no impide arrancar: avisa `theme.toml:LÍNEA: campo: mensaje`, no se toca y **todas** sus claves vuelven a fábrica (incluido `restore = true`); solo en «Recargar configuración» se conserva el modo del editor en uso.

## Políticas

El guardia analiza cada sentencia antes de ejecutarla y aplica la acción del ambiente:

| Acción | Efecto |
|---|---|
| `allow` | Pasa. |
| `confirm` | Modal de confirmación. |
| `confirm_typing_name` | Hay que escribir el texto exacto para habilitar el botón. |
| `block` | No se envía. |

Reglas (`policies.toml`, una tabla `[policies.<nombre>]`; cada ambiente nombra la suya): `delete_without_where`, `update_without_where`, `select_without_where_or_limit`, `drop`, `truncate`, `ddl`, `write`, `unclassified`, más `read_only = true` (solo pasan lecturas puras; el servidor también lo impone). Una clave desconocida falla con archivo y línea. Si el guardia no puede clasificar una sentencia, aplica la acción más estricta; un destructivo sin regla pide confirmación como mínimo.

```toml
schema_version = 6

[policies.develop]
write = "confirm"                      # recomendado en develop
delete_without_where = "confirm"

[policies.production]
read_only = true                       # recomendado en producción
delete_without_where = "block"
drop = "block"
ddl = "confirm_typing_name"
```

Plantillas del gestor («Ambientes y políticas»): `open` (sin reglas), `strict` (bloquea `delete_without_where`, `update_without_where`, `drop` y `truncate`; `ddl` = `confirm_typing_name`; `write` = `confirm`) y `read_only` (solo lectura, toda escritura bloqueada).

Recomendación: `write = "confirm"` en develop, para que ninguna escritura salga sin que la veas, y `read_only` en producción. Para escribir en producción, usa una conexión aparte en un ambiente con otra política.

## TLS, authSource y túneles

**TLS** (pestaña Avanzado, o `[connections.tls]`):

| Modo | Efecto |
|---|---|
| `disabled` | No exige TLS (un servidor que cifra conecta cifrado). |
| `required` | Cifra, sin verificar el certificado. |
| `verify_ca` | Verifica la CA (`ca_file`), no el nombre. |
| `verify_full` | Verifica la CA y el nombre del servidor. |

Opcionalmente `client_cert_file` y `client_key_file` (en MongoDB, un solo PEM con ambos). Falla cerrado: con un modo distinto de `disabled`, si el cifrado no se confirma, la conexión se cierra. «Probar conexión» muestra el cifrado negociado.

**authSource** (solo MongoDB): base donde está definido el usuario; por defecto `admin`.

**Túneles.**

- **SSH:** usa el `ssh` del sistema (`ssh -L`), con puerto, usuario, llave y salto opcionales; IPv6 literal entre corchetes. Los hosts nuevos se aceptan con `accept-new`.
- **SOCKS5:** host y puerto (1080), con usuario y contraseña opcionales (RFC 1929). La contraseña del proxy vive en el llavero. Con usuario y sin contraseña no conecta.

## MongoDB

Las conexiones `mongodb` usan las mismas pantallas. Diferencias:

- El árbol dice «colecciones» y «campos»; el editor resalta JavaScript y entiende un subconjunto estricto (sin JavaScript arbitrario). Sentencias separadas por `;` o salto de línea.
- `f7` envuelve la sentencia como `.explain("queryPlanner")` y `shift+f7` como `.explain("executionStats")` (ejecuta la lectura). Solo `find` y `aggregate` de lectura (sin `$out` ni `$merge`); lo demás se rechaza con «EXPLAIN no aplica».
- Comparar esquemas no aplica.
- Grid editable: la clave es `_id` (no se edita). Solo se editan escalares simples (int, long, double, string, bool); los anidados, fechas, decimales, ObjectId y campos con `$` o punto son de solo lectura. Vaciar es `deleteMany({})` y el guardia lo trata como `delete_without_where`.
- Exportar: los documentos se aplanan (`address.city`). NDJSON y JSON llevan todas las claves; CSV falla con «columnas nuevas» si los documentos son heterogéneos.

## Atajos

Valores de fábrica (`KEYMAP`). Cámbialos en `~/.config/tdb/keymap.toml`:

```toml
schema_version = 6

[keys]
execute = ["ctrl+enter", "f5"]   # las teclas de una acción reemplazan las de fábrica
execute_all = ["f12"]
```

Reglas: nombres de tecla de Textual (`cmd` se escribe `super`); una tecla no puede estar en dos acciones; `shift+letra` se rechaza (usa `ctrl+shift+letra`). Ante cualquier error la tui arranca con los atajos de fábrica y lo avisa con archivo y línea. `ctrl+p` > «Recargar configuración» aplica los cambios sin reiniciar. `uvx --from textual-dev textual keys` o `topodb --probe-keys` muestran lo que envía tu terminal.

| Acción (clave en `keymap.toml`) | Teclas |
|---|---|
| Ejecutar (`execute`) | `ctrl+enter`, `f5`, `ctrl+e`, `super+enter` |
| Ejecutar todo (`execute_all`) | `f6` |
| Cancelar ejecución, exportación o envío de cambios (`cancel_run`) | `esc` |
| Editor: comentar o descomentar líneas (`toggle_comment`) | `ctrl+slash`, `ctrl+underscore`, `ctrl+shift+7` |
| Nueva pestaña (`new_tab`) | `ctrl+n` |
| Cerrar pestaña (`close_tab`) | `ctrl+w` |
| Pestaña anterior (`prev_tab`) | `ctrl+alt+left` |
| Pestaña siguiente (`next_tab`) | `ctrl+alt+right` |
| Mover la pestaña a la izquierda / derecha (`move_tab_left`, `move_tab_right`) | `ctrl+alt+shift+left` / `ctrl+alt+shift+right` |
| Centro de notificaciones (`notifications`) | `f10` |
| Editor: siguiente sentencia con ✗ o ⚠ (`next_mark`) | `alt+n` |
| Editor: sentencia anterior con ✗ o ⚠ (`prev_mark`) | `alt+p` |
| Editor: detalle de la marca (`mark_detail`) | `alt+i` |
| Alternar editor vim/normal (`toggle_editor_mode`) | `alt+v` |
| Barra lateral (`toggle_sidebar`) | `ctrl+b` |
| Foco al panel de la izquierda, abajo, arriba o derecha (`focus_left`, `focus_down`, `focus_up`, `focus_right`) | `alt+h`, `alt+j`, `alt+k`, `alt+l` (en el buscador del árbol, `alt+l` es `Cargar`) |
| Reconectar (`reconnect`) | `ctrl+r`, `alt+shift+r` |
| Página siguiente (`next_page`) | `f8` |
| Exportar CSV (`export_csv`) | `f2` |
| Exportar JSON (`export_json`) | `f3` |
| Exportar todo el resultado (`export_all`) | `ctrl+shift+e` |
| Historial (`history`) | `f9` |
| EXPLAIN (`explain`) | `f7` |
| EXPLAIN ANALYZE (`explain_analyze`) | `shift+f7` |
| Comparar esquemas (`schema_diff`) | `ctrl+shift+d` |
| Autocompletar (`complete`) | `ctrl+space`, `ctrl+@` |
| Olvidar contraseña guardada (`forget_password`) | `ctrl+shift+f` |
| Gestor de conexiones (`connections`) | `alt+c` |
| Elegir base de datos (`pick_database`) | `f4` |
| Ayuda (`help`) | `f1` |
| Salir (`quit`) | `ctrl+q` (confirma si hay transacción o ejecución) |
| Mostrar u ocultar el panel de datos (`toggle_data_panel`) | `ctrl+shift+b`, `alt+d` |
| Panel de datos: recargar (`data_reload`) | `alt+r` |
| Panel de datos: página anterior / siguiente (`data_prev_page`, `data_next_page`) | `alt+left` / `alt+right` |
| Copiar la selección con el formato por defecto (`copy_selection`) | `ctrl+c` (con foco en una cuadrícula) |
| Seleccionar todo lo cargado (`select_all_cells`) | `ctrl+a` (con foco en una cuadrícula) |
| Copiar celda (`copy_cell`) | `c` (con foco en resultados) |
| Copiar fila (`copy_row`) | `C` |
| Ordenar columna (`sort_column`) | `o` (o clic en el encabezado de resultados) |
| Enviar cambios (`submit_edits`) | `ctrl+s` (con foco en la cuadrícula) |
| Descartar cambios (`revert_edits`) | `ctrl+z` (con foco en la cuadrícula) |
| Poner NULL (`set_null`) | `ctrl+0`, `alt+0` (en el campo de edición) |

En [modo vim](#modo-vim) el editor se queda con `ctrl+r` siempre, y con `esc` y `ctrl+w` según su estado.

Fijas, fuera de `keymap.toml`: `ctrl+p` (paleta), `/` o `ctrl+f` y `alt+m`, `alt+l` (buscador del árbol), `f2`, `Enter` y doble clic (editar celda), `Enter`, `Esc` y flechas en menús, modales y autocompletado.

## Solución de problemas

| Síntoma | Causa y solución |
|---|---|
| `ctrl+enter` no hace nada | La terminal lo manda igual que Enter. Usa `f5` o `ctrl+e`, o añade el `map` de kitty de [docs/terminal.md](terminal.md) y comprueba con `topodb --probe-keys` (debe mostrar `b'\x1b[27;5;13~'`). |
| `ctrl+r` no reconecta | El editor está en modo vim (rehacer). Usa paleta > «Reconectar», `ctrl+r` con el foco fuera del editor o `alt+shift+r` si tu terminal lo entrega (ver [terminal.md](terminal.md#modo-vim-y-teclas-alt)). |
| `cmd+enter` no responde | Cmd casi nunca llega a una app de terminal. Usa `f5` o `ctrl+e`. Sin verificar en Mac. |
| `ctrl+shift+…` no responde | Exige protocolo de teclado extendido (kitty lo tiene). Usa la paleta (`ctrl+p`). |
| Copiar no llega al portapapeles bajo tmux | `set -g set-clipboard external` y tmux 3.2 o superior; topodb usa `tmux load-buffer -w -`. Si falla, cae a OSC 52 y avisa. |
| Clic derecho abre el menú de tmux | Falta `set -g mouse on`, o `MouseDown3Pane` no tiene el enlace por defecto. |
| Error de llavero en Linux | Falta un servicio Secret Service (gnome-keyring o KeePassXC) corriendo y desbloqueado. |
| «La contraseña guardada fue rechazada» | Cambió en el servidor. Escribe la nueva; se reemplaza solo si funciona. |
| «Sesión ocupada» | Hay una operación en curso en esa conexión. Espera o cancela con `esc`. |
| El gestor dice que el archivo cambió | Otro proceso o tú lo editaron. Recarga; lo que tecleaste se conserva. |
| Un archivo de configuración no carga | La tui arranca con los valores de fábrica y avisa archivo, línea y campo. Corrige y `ctrl+p` > «Recargar configuración». |
| Un panel quedó diminuto o fuera de lugar | `ctrl+p` > «Restablecer diseño». |
| Iconos raros o sin fuente | `TDB_ICONS=ascii` o `icons = "ascii"` en `theme.toml`. |
| La conexión por túnel no abre | Prueba el mismo `ssh` a mano; «Probar conexión» en el formulario da el motivo exacto sin guardar nada. |

## Pruebas y desarrollo

```sh
uv sync
```

**Puerta (`scripts/gate.sh`).** Sin red, ~8200 pruebas, 2 s por prueba. Corre `ruff check`, `ruff format --check` y `pytest -n`. Es el hook `pre-commit`; el `pre-push` corre `--full`.

| Comando | Qué corre |
|---|---|
| `scripts/gate.sh` | Solo las pruebas de los servicios que cambiaron (en git, con y sin stage) y de quienes dependen de ellos. Un cambio en `contracts/`, `pyproject.toml` o `uv.lock` corre todo. Sin cambios con pruebas: solo lint. |
| `scripts/gate.sh --all` | Todas las pruebas rápidas. |
| `scripts/gate.sh --full` | Todo lo anterior más todos los trozos de los evals aleatorios y las pruebas `timing`, que miden tiempo real y corren solas al final. |

`TDB_GATE_WORKERS` ajusta los trabajadores (8 por defecto).

**Evals con servidores reales (`scripts/evals/run_evals.sh`).** Requiere Docker. Levanta MySQL 8, MariaDB, PostgreSQL, MongoDB, un bastión ssh, un proxy SOCKS5 y toxiproxy (proyecto compose `tdb-evals`), corre los evals y limpia. Un solo agente o terminal a la vez.

| Comando | Qué corre |
|---|---|
| `scripts/evals/run_evals.sh` (`--smoke`) | Por defecto: un caso representativo por área y por motor, unos 2 a 4 minutos. |
| `--changed` | Solo los evals de los servicios con cambios en git; sin cambios relevantes no levanta Docker. |
| `--all` | Todos, con 500 sentencias por script (cierre de fase, 10 a 17 minutos). |
| `--full` | Todos, con 5000 sentencias (antes de un deploy, nocturno). |

Opciones: `--only tunnel|driver|session|e2e|mongo` (repetible), `--quick` (200 sentencias), `--serial`, `--keep` (deja el entorno vivo) y `-- <args de pytest>`, por ejemplo `scripts/evals/run_evals.sh --all --only e2e -- -k tui_phase5`. Con el humo, un `-k` extra se combina con AND y puede no seleccionar nada: usa `--all` con `-k`.

Otros scripts: `scripts/install_check.sh` (instalación limpia desde el wheel) y `scripts/nightly.sh` (puerta completa y `run_evals.sh --full`; lo programas tú con cron o un timer de systemd). Detalle de cada área: `scripts/README.md` y el README de cada servicio.
