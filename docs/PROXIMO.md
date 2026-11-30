<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Plan de lo siguiente (tras 7.3): ctrl+enter, buscador del árbol, restauración de sesión, pestañas, ejecución visible, grid editable. -->
# Próximo (plan, sin desarrollar)

Orden propuesto tras cerrar 7.3. Cada paso lleva pruebas de puerta, evals y eval real de la tui con Docker.

## PRIMERO al reanudar (pedido por Jesús, sesión cerrada el 2026-11-25)

**1. Cuelgue intermitente en la prueba de latencia: RESUELTO (2026-11-26).**
- Causa: fallo del arnés de pruebas de Textual 8.2.8, no de la tui. Al salir, la app detiene su animador antes de cerrar los widgets; si uno anima en ese hueco, `Pilot.press("ctrl+q")` espera `Animator.wait_until_complete()` para siempre. La ejecución ya había terminado y las sesiones estaban cerradas. La app real no espera al animador.
- Corrección: `services/tui/tests/pilot_guard.py` (instalada en las pruebas y los evals de la tui y en los evals con Docker), con regresión en `test_tui_pilot_guard.py`. Verificado: 10 de 10 corridas reales en verde (antes fallaban 2 de 6). La guarda usa `app._running` y `Animator`, privados de Textual: revisar al subir de versión.
- Además: `Tui.mark()` era un índice sobre el registro de avisos, que recorta a 200; ahora marca la última entrada. La prueba tiene tope de ejecución (70 s) y un vigilante (`hang_watch.py`) que, tras 40 s sin avance, vuelca estado, cadenas de `await` e hilos en `$TDB_EVAL_HANG_DIR`.

**2. Medición de latencia (resuelto).** La «regresión» era de medición: `Pilot.press` espera a que todo el proceso quede ocioso, hilos del driver incluidos. La prueba mide tecla, cursor y repintado (`key_to_screen`), con p95 < 100 ms, máximo < 350 ms y CPU < 0,6 de un núcleo. `test_hang_harness.py` comprueba que detecta un cursor bloqueado.

**3. Cierre.** `scripts/gate.sh --full`, `pre-commit run --all-files` y `python3 scripts/scan_sensitive.py`; los commits (Conventional Commits en español, sin atribución) y el `git push` los ejecuta Jesús. No hay commits posteriores a `1fbd95b`.

**4. Hallazgos del pase de Docker sin atender.**
- Intermitentes: ver abajo.
- RESUELTO (2026-11-26): clic en `‹` y `›` activa la pestaña oculta de ese lado.
- RESUELTO (2026-11-26): desconectar, vaciar o eliminar una tabla, cambiar de base en PostgreSQL y editar o borrar la conexión preguntan antes de perder cambios pendientes (`test_tui_pending_close.py`).

**5. Mejoras:** P8 y la primera entrega de P7 hechas (2026-11-26); queda el segundo paso de P7. El tema no se toca (decidido por Jesús).

**Intermitentes del punto 4:** `rapid_loads[postgresql]` y `rotated_stored_password[mariadb]` no se reprodujeron (5 de 5 corridas en verde cada uno, 2026-11-26). `rapid_loads` moría por tiempo, igual que el cuelgue al salir ya corregido; no está demostrado que fuera la misma causa.

---

## P0. ctrl+enter (resuelto en Linux)
Resuelto: kitty mandaba `\r`; con el `map` de `docs/terminal.md` funciona. Falta verificar en Mac. Notas del diagnóstico:
- Dentro de tmux, `ctrl+enter` llega según lo que mande kitty. Probado en un tmux aislado con la misma config de Jesús (`extended-keys on`, formato `xterm`): si la terminal manda `CSI 27;5;13~` o `CSI 13;5u`, tdb lo lee como `ctrl+enter`; si manda `\r` llega `enter` y si manda `\n` llega `ctrl+j`.
- Arreglo del lado de kitty, sin tocar tdb: en `~/.config/kitty/kitty.conf` añadir
  `map ctrl+enter send_text all \x1b[27;5;13~` y `map shift+enter send_text all \x1b[27;2;13~`, y recargar con `ctrl+shift+f5`.
- Para confirmar la causa: `./services/tui/run.sh --probe-keys`, pulsar `ctrl+enter` y anotar los bytes.
- Según el resultado: si llega `\n`, añadir `ctrl+j` como alias de ejecutar (con prueba); documentarlo en `docs/terminal.md`.

## P1. Buscador de tablas del árbol, estilo DataGrip
**Estado P1: HECHO en el stage (2026-11-25)** (`tree_search.py`, `schema_tree.py`, `table_actions.py`; README de la tui). Límite: conexiones y bases sin coincidencias quedan visibles y colapsadas (no se ocultan); PostgreSQL carga esquemas (hasta 15) y sus tablas con `alt+l`.
- Ya existe un filtro básico en 7.3 (`/` o `ctrl+f` con el foco en el árbol). Mejora:
  - Resaltar la coincidencia dentro del nombre (como el recuadro de DataGrip), insensible a mayúsculas y acentos.
  - Expandir automáticamente los padres de cada coincidencia y ocultar el resto; contador «N de M».
  - Buscar en todo lo ya cargado y, opcionalmente, cargar las tablas de la base activa para buscar en ellas (cola serializada).
  - Flechas arriba y abajo recorren coincidencias mientras se escribe; Enter abre la tabla (datos); Esc limpia y restaura el estado de expansión previo.
  - Mensaje claro cuando no hay coincidencias; modo subcadena y modo difuso.
- Aceptación: la tabla `llx_user` aparece escribiendo `llx` o `lxus`, con el recuadro; Esc deja el árbol como estaba.

## P2. Cómo se ejecuta (respuesta y mejora visible)
- Hoy: con texto seleccionado, `ctrl+e`/`f5`/`ctrl+enter` ejecutan solo lo seleccionado (todas las sentencias que contenga). Sin selección ejecutan la sentencia que contiene el cursor; si el cursor está entre sentencias o tras el último `;`, la sentencia anterior más cercana. `f6` ejecuta todo el script.
- Mejora: resaltar en el editor la sentencia que se va a ejecutar (fondo sutil de la paleta, como el rectángulo de DataGrip), indicador en la barra de estado «Ejecutará: líneas N-M» y la misma idea en la ayuda `f1`.
- Cubrir con pruebas de propiedad: para scripts de 1..20 sentencias y cursores en todas las posiciones, la sentencia resaltada es la que `plan(CURSOR)` ejecutaría.

**Estado P2: HECHO en el stage (2026-11-25).** Resalte con `session.statements` a 150 ms, «Ejecutará: líneas N-M» en la barra, propiedad resaltado = `plan(CURSOR)` con el parser real. Falta solo la mención en `f1` más allá de la nota de dos líneas ya añadida.

### P2b. Indicador visual de ejecución en curso

**Estado P2b: HECHO salvo lo marcado «pendiente» (2026-11-25).** Hecho: spinner y tiempo en vivo en la línea, ✓ ✗ ⊘ ⚠ 🛡 ● por sentencia con persistencia y borrado por huella, aviso del guard en tiempo de ejecución (⚠ mientras el modal, ⊘ al declinar, 🛡 sin enviar), barra de actividad con «N en curso» y estilo de aviso a los 3 s, spinner en pestañas (editor y datos), «Ejecutando… m:ss» y filas/velocidad de exportación en resultados, temporizador de 100 ms que solo refresca las líneas con spinner, iconos ASCII, contraste en los 4 temas. **Hecho en la tui (2026-11-25, sin Docker):** ⚠ por `warnings` del contrato v7 (primera en la línea, todas en el tooltip y el detalle, aviso con el conteo al terminar), saltos `alt+n`/`alt+p` entre ✗ y ⚠ (cíclicos; `]`/`[` escriben texto y `ctrl+k` borra hasta el fin de línea, por eso no se usan) y detalle `alt+i` con Copiar. **Hecho (2026-11-26):** marcas restauradas con P3, destello de pestaña y zona «Ejecutar»/«Detener» en la barra de contexto. Los tiempos de `Tx` quedan diferidos con la transacción manual (decidido por Jesús). **Eval real con Docker (lo corre otro):** ver el reporte de cierre (spinner visible con `SELECT SLEEP(5)` y ✓ con tiempo real, ✗ ante error del servidor, ⊘ con `esc`, `DELETE` sin `WHERE` en `strict` con confirmación antes de enviar, 🛡 sin tráfico, script de 8 sentencias).
- Hoy solo sale un aviso «Ejecutando…» que desaparece. Hace falta algo permanente mientras dure la tarea (consulta, exportación, carga de datos de tabla, carga del árbol, conexión).
- Barra de actividad en la barra de estado: spinner animado, qué se ejecuta (conexión, base, `SELECT …` abreviado), tiempo transcurrido en vivo (`0:07`) y la tecla para cancelar (`esc`). Si hay varias tareas, contador «2 en curso».
- En la pestaña de la consola y en la pestaña de datos que ejecuta: spinner y color de ambiente pulsando; el botón Ejecutar pasa a Detener. La sentencia en curso queda resaltada en el editor (P2) con marca de «ejecutando».
- Panel de resultados: «Ejecutando… 0:07» con spinner hasta que llegue la primera página; progreso de filas en exportaciones (`ExportProgress`: filas y velocidad).
- **En la línea del editor, como DataGrip (pedido por Jesús con captura):**
  - Mientras corre, la primera línea de la sentencia muestra en el margen (donde va el número de línea) un spinner animado, y al final de esa línea, atenuado, el tiempo transcurrido en vivo (`3 s`; menos de 1 s en ms, de 1 min en `1:07`). Toda la sentencia en ejecución queda resaltada con fondo sutil.
  - Al terminar, el spinner pasa a una marca ✓ (éxito) o ✗ (error, en rojo) en el margen y el tiempo final queda atenuado al final de la línea (`415 ms`) hasta la siguiente ejecución o edición de esa sentencia. Cancelada: marca ⊘.
  - Con varias sentencias en un script (`f6`), cada una muestra su estado en su línea: en cola (punto atenuado), ejecutando (spinner), terminada (✓ y tiempo).
  - Técnica: `SqlEditor` (subclase de `TextArea`) sobrescribe `render_line` para sustituir el margen y añadir el texto virtual al final de la línea, sin cambiar la altura ni el ancho del contenido, y un temporizador de 100 ms refresca solo las líneas afectadas (no el editor entero). Si el texto se edita, las marcas de líneas desplazadas se corrigen por el rango de la sentencia (`Statement.start/end`) o se descartan.
  - Aceptación: la prueba con `SELECT SLEEP(5)` ve el spinner y el contador avanzar en la línea correcta, la marca ✓ con tiempo al terminar, ✗ ante un error y ⊘ al cancelar con `esc`; con un script de 3 sentencias cada línea muestra su propio estado; clics y posiciones estables; contraste del tiempo atenuado en los 4 temas.
- **Estado de cada sentencia en el margen (segunda captura de Jesús):** las marcas persisten en todas las sentencias ya ejecutadas del script, no solo en la última, como DataGrip (✓ con el tiempo al final de la línea). Estados:
  - ✓ correcta (verde); ✗ falló (rojo, con el mensaje del servidor); ⚠ requiere atención (amarillo); ⊘ cancelada o confirmación declinada; 🛡 bloqueada por el guard (naranja, con la regla); ● en cola (atenuado); spinner mientras corre.
  - **Aviso en tiempo de ejecución, antes de enviar (aclarado por Jesús):** no hay análisis mientras se escribe; es solo el guard en runtime. Al pulsar ejecutar, `plan()` clasifica la sentencia y, si exige confirmación (`UPDATE` o `DELETE` sin `WHERE`, `DROP`, `TRUNCATE`, DDL, `SELECT` sin `WHERE` ni `LIMIT` en estricta, o cualquier regla `confirm` o `confirm_typing_name` del ambiente), la sentencia queda marcada con ⚠ «esperando confirmación» en su línea y se abre la confirmación que ya existe (en producción, escribir el nombre exacto), con el motivo de la regla. Nada se envía al servidor hasta confirmar. Al aceptar pasa a spinner y luego a ✓ o ✗; si se declina, a ⊘; si el guard bloquea (`block` o `read_only`), a 🛡 con la regla y sin enviar nada. Es trabajo de la tui sobre lo que `plan()` ya devuelve (decisión y riesgos): no cambia el guard ni la sesión, y no necesita `session.statements()`.
  - ⚠ «requiere atención» después de ejecutar se define así: el servidor devolvió advertencias (`warning_count` y `SHOW WARNINGS` en MySQL/MariaDB, `NOTICE`/`WARNING` en PostgreSQL), un `UPDATE`/`DELETE` afectó 0 filas, el resultado quedó truncado o parcial, o la conexión se perdió y se reconectó durante la ejecución.
  - Pasar el cursor del ratón o `ctrl+k` sobre la marca muestra el detalle (mensaje, advertencias, filas afectadas, tiempo, conexión y base); `]`-`[` o atajo propio saltan a la siguiente o anterior sentencia con ✗ o ⚠; el panel «Mensajes» y el centro de notificaciones (P2c) guardan el mismo detalle.
  - La marca se conserva mientras no cambie el texto de esa sentencia (se invalida por rango y huella del texto) y se borra al editarla; no sobrevive a cambiar de conexión o de base activa; opcionalmente se restaura con P3 sin tiempos viejos engañosos.
  - Dependencia de contrato: `StatementReport` necesita `warnings` (tupla de textos acotada) y `affected_rows`; el driver debe llenarlos (MySQL/MariaDB `warning_count`, PostgreSQL notices del cursor, Mongo `writeConcernError`/`nModified`). Es un campo aditivo con migración de contrato (v7) y evals de driver y session.
  - Colores e iconos con variables del tema (con alternativa ASCII `v x ! -` si no hay fuente adecuada) y contraste verificado en los 4 temas.
  - Aceptación: un script de 8 sentencias con éxito, error, advertencia real de MySQL (`INSERT` con valor truncado), `UPDATE` de 0 filas, `DELETE` sin `WHERE` (⚠ al ejecutar, pide confirmación antes de enviar y con confirmación exacta queda ✓), bloqueo del guard (🛡 al ejecutar, sin enviar nada) y cancelación muestra el estado correcto en cada línea; las marcas sobreviven a ejecutar otra sentencia y desaparecen al editar la suya; eval real con Docker en los 3 motores y Mongo.
- Tareas largas: tras 3 s el indicador cambia de estilo (aviso) y sugiere cancelar; al terminar, aviso de éxito o error con el tiempo total, y un destello breve en la pestaña si el usuario estaba en otra.
- El indicador debe seguir vivo aunque el bucle esté ocupado (animación por temporizador de Textual, no bloqueante), nunca cambiar la altura de ningún widget (los clics dependen de posiciones estables) y respetar el tema Catppuccin.
- Aceptación: una consulta de 10 s (`SELECT SLEEP(10)`) muestra spinner y contador desde el primer segundo hasta que termina o se cancela; la prueba real con Docker verifica que el indicador aparece, avanza y desaparece, que `esc` lo detiene, y que no queda ninguno tras un error o una conexión perdida.

## P2c. Avisos más sutiles y centro de notificaciones
**Estado P2c: HECHO en el stage (2026-11-25)** (aspecto sutil, centro `f10`, insignia, `[notifications]` con `mode` y `toast`, 200 últimas; ; `timeout_info`, `timeout_warning`, `timeout_error` (1 a 60 s) y `position` ya configurables en `theme.toml`, 2026-11-25).
Medido: la tui emite 186 llamadas a `notify` (83 de advertencia o error, ~100 informativas). Al ejecutar varias cosas seguidas los avisos «Ejecutando…», «Ejecución completada…» y «N filas cargadas» se apilan sobre los resultados (Textual los muestra 5 s, con borde, sin límite de cantidad). El registro `notifications_log` ya existe (lo usan las pruebas).
- **Tres niveles:**
  - *Estado rutinario* (ejecutando, completada, N filas cargadas, pestaña cerrada, panel visible/oculto, conectando): sin aviso emergente. Va a la barra de actividad (P2b), a la pestaña «Mensajes» y al centro de notificaciones.
  - *Información útil* (exportado a esta ruta, copiado, conectado, base cambiada): aviso sutil de una línea, 2,5 s.
  - *Atención* (advertencia, error, bloqueo del guard, conexión perdida): aviso visible más tiempo (6 s advertencia, 10 s error) con el detalle, siempre registrado.
- **Aspecto sutil:** sin borde grueso, fondo `surface0`, barra de color por severidad, una línea (texto largo se recorta; el completo queda en el centro), ancho máximo 60, máximo 3 visibles (el más antiguo se retira), sin tapar la tabla de resultados (esquina inferior derecha sobre la barra de estado o superior derecha, configurable), sin cambiar la altura de ningún widget.
- **Fusión:** el mismo mensaje repetido en menos de 1 s se fusiona («200 filas cargadas ×3») en lugar de apilarse.
- **Centro de notificaciones:** pantalla con la lista (hora, severidad, texto completo, conexión), filtros por severidad, copiar y limpiar; atajo propio (`f10` o `ctrl+shift+n`, sin conflictos) y comando de paleta. Insignia en la barra de estado con el número sin leer, en rojo si hay errores. Se conservan las últimas 200 (y se restauran con P3).
- **Configuración:** `notifications` en `theme.toml`: `mode = "quiet" | "normal" | "verbose"` (quiet = solo atención; verbose = como hoy), tiempos, posición y `toast = false` para dejar solo el registro.
- **Pruebas:** propiedad de 1..50 eventos rápidos: nunca más de 3 avisos visibles, todos quedan en el registro, los errores nunca se pierden ni se fusionan con otros; los eventos rutinarios no crean aviso en modo `normal`; fusión correcta; alturas estables; contraste del aviso en los 4 temas. Eval real con Docker: 20 consultas rápidas seguidas dejan ≤3 avisos visibles y el centro las contiene todas.
- **Orden (decidido por Jesús):** se entrega todo junto en un mismo paso (niveles, aspecto sutil, fusión, centro, configuración). Dentro del paso, primero lo barato (política de niveles y tope de 3 visibles) y luego el centro. Depende de P2b: la barra de actividad sustituye a los «Ejecutando…», así que P2b y P2c van seguidos.

## P3. Recordar el estado al cerrar y reabrir (sesión)
**Estado P3: HECHO en `tui` (2026-11-25)** sin Docker: `session_state.py`, `restore.py`, `theme.toml` (`restore`, `restore_production_text`) y `tests/test_tui_session_restore.py` (ver `services/tui/README.md`, «Recordar la sesión»). **Pendiente:** el eval real con Docker (abajo); verificar a mano SIGHUP en kitty+tmux (cerrar la ventana y reabrir); opción «reconectar al inicio» (fuera de alcance por decisión: nada conecta solo); marcas y centro de notificaciones restaurados, base por consola y orden de pestañas HECHOS (2026-11-26).
- **Eval real pendiente (un caso corto dentro del humo, MySQL):** abrir la tui real con 3 consolas (una en producción con texto), 2 tablas con filtros y página 2 y el árbol con una base expandida; salir con `ctrl+q`; comprobar `session.toml` (0600, sin el texto de producción); reabrir y ver todo sin conexiones (cero sesiones al servidor); ejecutar desde una consola (conecta y la base guardada queda activa con `USE`); clic en «Cargar datos» y ver las filas y la página correctas; archivo corrupto cae limpio con aviso.
Archivo de estado propio (`session.toml`, directorio de estado `~/.local/state/tdb`, 0600, escritura atómica, tolerante a corrupción y versionado). Guardado con retardo (2 s) ante cambios y al salir (también al cerrar la terminal).
- **Árbol:** nodos expandidos, nodo seleccionado y filtro.
- **Consolas:** las pestañas de editor con su texto, cursor, conexión, base elegida, pestaña activa y orden. Los textos pueden tener datos sensibles: archivo 0600, opción `restore = false` y modo «no recordar texto» en conexiones de producción.
- **Pestañas de datos:** tabla, base o esquema, filtros WHERE/ORDER BY, página y tamaño. Al reabrir NO cargan datos: muestran el marcador «Cargar datos» y cargan con clic, Enter o la tecla de recarga, como en DataGrip.
- **Diseño:** tamaños de los divisores, visibilidad del panel de datos y tema.
- **Conexiones:** al reabrir aparecen marcadas «desconectada» con su contexto visible. No se conecta nada solo: se conecta al usar la consola (pide contraseña o usa el llavero). Opción para reconectar las abiertas al inicio, nunca producción sin preguntar.
- Aceptación: cerrar con 3 consolas, 2 tablas y el árbol expandido, reabrir y encontrar lo mismo; archivo corrupto cae a estado limpio con aviso; ninguna prueba toca el HOME real.

## P4. Pestañas más visibles (diseño)
**Estado P4: HECHO (2026-11-26)**, incluido reordenar pestañas (`ctrl+alt+shift+←/→` y paleta) (`tab_label.py`, `app.refresh_tabs`, `DataTabBar`). `ctrl+alt+←/→` hechos (antes `pageup`/`pagedown`; cambiados porque el teclado de Jesús no las tiene). «Modificada» en consolas = texto cambiado desde la creación o la última ejecución; en datos = filtros sin aplicar (más los cambios de celdas pendientes de P5).
- Pestaña activa con fondo propio y subrayado del color del ambiente; inactivas legibles (no atenuadas hasta desaparecer), con insignia del ambiente, icono por tipo (consola o tabla) y motor, marca de «modificada», botón de cierre y desbordamiento con desplazamiento.
- Atajos para cambiar de pestaña (`ctrl+alt+←/→`) y reordenar. Revisar contraste en los 4 temas catppuccin con la prueba existente.

## P5. Grid editable (antes 7.4)
**Estado P5: HECHO en `tui` (2026-11-25)** sin Docker: `edit_model.py`, `grid_edit.py`, `edit_screens.py`, `table_edits.py` (ver `services/tui/README.md`, «Cuadrícula editable»). `session`, `driver` y `contracts` ya estaban. Falta el eval real con Docker (ver abajo) y la verificación manual en kitty de `ctrl+0`/`alt+0`. Añadido (2026-11-25): `esc` cancela el envío en curso con `session.cancel()` (pendientes intactos, «Ediciones canceladas, nada se aplicó») y los pendientes persisten en `session.toml` (no en producción) y se reaplican al cargar la pestaña con «N cambios pendientes recuperados»; eval real: cancelar un `apply_edits` lento y reabrir con pendientes.
- Celdas editables con `F2` o doble clic, cambios pendientes resaltados, `Submit` y `Revert`, vista previa del `UPDATE` exacto, ejecución en una transacción por plan, guard y política del ambiente, historial.
- Contrato nuevo (v6): `RowChange`; `driver.apply_changes` parametrizado, `session.apply_edits`. Solo con clave primaria o única; sin ella, solo lectura con aviso. Insertar y borrar filas en un segundo paso.

- **Eval real pendiente (un caso corto por motor, dentro del humo):** abrir una tabla con PK en la tui real, editar una celda, ver la vista previa, enviar y comprobar en el servidor el valor nuevo; un insert y un delete en la misma pasada; un conflicto (otro cliente borra la fila) que debe dar `EditFailed` con rollback y los pendientes intactos; ambiente con `confirm_typing_name`; ambiente `read_only` sin botones; tabla sin PK y vista de solo lectura; MongoDB por `_id` con un campo anidado de solo lectura y claves no texto (ObjectId, fecha, decimal) para confirmar que el texto de la clave encuentra la fila.

## P6. Gestor de conexiones dentro de la tui (aprobado por Jesús)
**Estado P6: HECHO en `tui` (2026-11-25)** sin Docker: `conn_model.py`, `conn_form.py`, `conn_manager.py`, `conn_ops.py` y `tests/test_tui_connmgr.py` (ver `services/tui/README.md`, «Gestor de conexiones (P6)»). `session.store_password` ya existe y hay caso real (`test_tui_flows_conn_manager`; no se ha cotejado contra toda la aceptación de abajo). (3) HECHO (2026-11-25): «Importar de DataGrip…» abre un modal con ensayo y aplicar (`import_screen.py`; `test_tui_structure.py` permite `tdb_importer`); límite: si el grupo de DataGrip no tiene ambiente y política en un `policies.toml` ya existente, el ensayo lo avisa y «Aplicar» queda deshabilitado (el importer no crea políticas al fusionar); (4) verificar a mano en kitty la tecla `alt+c`.
Hoy solo se importan conexiones; hay que poder crear, editar, duplicar y eliminar. Va después de P5. `config` ya ofrece `add_connection`, `update_connection`, `remove_connection`, `update` y `update_policies` con bloqueo de archivo y escritura atómica; `contracts` valida cada campo; `secrets` maneja el llavero.
- **Gestor (pantalla propia):** se abre con tecla, paleta y clic derecho en el árbol («Nueva conexión», «Editar», «Duplicar», «Eliminar»). Lista con carpetas y ambientes a la izquierda y formulario a la derecha; mover una conexión de carpeta y renombrar carpetas.
- **Formulario (modal grande, diseño 7.2), con pestañas:**
  - *General:* nombre, carpeta (autocompleta las existentes), motor (propone su puerto por defecto), host, puerto, usuario, base opcional, ambiente. El ID se genera del nombre (slug) y no cambia al editar.
  - *Túnel:* ninguno, ssh (host, puerto, usuario, llave, salto; IPv6 admitido) o proxy SOCKS5 (con autenticación opcional, ver contrato v6).
  - *Seguridad:* ambiente y la política que aplica (muestra sus reglas) y `read_only`.
  - *Avanzado (contrato v6):* TLS (desactivado, requerido, verificar CA con ruta del certificado) y, en MongoDB, `authSource`.
  - Validación en vivo con los mismos contratos (`HOST_RE`, rangos, anti-inyección de opciones); el error sale junto al campo y no se guarda con errores.
- **Probar conexión (incluido):** botón que abre túnel y sesión temporales sin guardar nada y muestra versión del servidor y latencia, o el motivo del fallo. Modo aparte en `session` (`test_connection`): sin historial, sin estado y sin tocar la configuración; el túnel y la sesión se cierran siempre.
- **Contraseña:** campo enmascarado; va al llavero bajo `secret_ref`, nunca al TOML ni a logs. Casillas «Recordar en el llavero» / «Pedir siempre». En edición vacío = no cambiar; botón «Olvidar contraseña guardada».
- **Ambientes y políticas:** gestor sencillo de ambientes (nombre, color de la paleta, política) y plantillas de política (abierta, estricta, solo lectura) que escriben `policies.toml`. Un ambiente nuevo parte del piso seguro (confirmar).
- **Seguridad de las operaciones:** copia `.bak` antes de la primera escritura de cada sesión; eliminar pide confirmación y avisa de consolas abiertas (se cierran) y contraseña guardada (se ofrece borrar), y en producción exige escribir el nombre exacto; editar host, puerto o túnel con sesión abierta pide reconectar y se bloquea con transacción abierta; si el archivo cambió a mano, recargar antes de guardar. Opción «Importar de DataGrip…» que reutiliza el flujo del importer (ensayo en seco y `--apply`).
- **Contrato v6:** `Connection.tls` (modo y rutas de certificado, sin secretos en el TOML), `authSource` para MongoDB y credenciales de proxy SOCKS5 (usuario y `secret_ref`). Migración v5→v6 sin cambiar datos; el driver aplica TLS en los 3 motores y Mongo; el túnel envía la autenticación SOCKS5; fixtures y evals de contracts/config/driver/tunnel.
- **Por servicio:** `tui` (gestor, formulario, ambientes, confirmaciones, menús), `session` (`test_connection`), `config` (copia `.bak`, detección de cambios externos), `driver`, `tunnel` y `contracts` (v6).
- **Pruebas y evals:** propiedad (todo formulario válido produce un `connections.toml` que `load_dir` acepta; uno inválido nunca se guarda); búsqueda automática de que la contraseña no aparece en archivos, historial ni logs; edición concurrente con el bloqueo de archivo; clics reales con posiciones estables al enfocar; eval real con Docker: crear una conexión en la tui, probarla, conectar, editarla, reconectar y borrarla, con un caso por túnel ssh y uno con TLS; sabotajes.
- **Entrega sugerida:** primero formulario, probar conexión y contraseña (con contrato v6); después gestor de ambientes y carpetas.

## Ajustes de diseño tras revisar capturas (2026-11-25, hechos, solo `tui`)
- **Colores de ambiente armonizados con el tema.** Antes: color de `connections.toml` tal cual. Ahora: acento Catppuccin si es saturado (50 % o más) o está a 35° o menos; si no, 70 % color (saturación 80 %) y 30 % fondo; texto a 4.5:1. `theme.toml` `[environments] harmonize` (true por defecto).
- **Borde del editor.** Antes: color crudo del ambiente siempre. Ahora: `round` de 1 celda con color armonizado solo con foco; sin foco, `$panel`. El borde se mantiene fino (`round`) siempre; `tab` salta los divisores.
- **Árbol sin barra horizontal.** Antes: `overflow-x: auto`. Ahora: `hidden`, nombres con `…` y tooltip.
- **Pestañas del editor.** Antes: relleno 0 1 sin margen (2 celdas sin color entre textos). Ahora: relleno 0, margen derecho 1 y espacios dentro de la etiqueta coloreada.
- **Reparto de fábrica.** Antes: 50/50. Ahora: 40 % editor y 60 % resultados; `layout.toml` guardado manda y «Restablecer diseño» usa los nuevos valores.

## Modo vim (editor intercambiable normal/vim)
**Estado: HECHO en `tui` (2026-11-25)** sin Docker: motor `vimedit` integrado (`vim_mode.py`, `vim_actions.py`, `theme.toml` `[editor] mode`, `alt+v` y paleta, indicadores, `:w` `:q` `:wq` `:run`, ratón, autocompletado en Insert). Detalle y reparto de teclas en `services/tui/README.md`, «Modo vim».
- **Límites:** cursor de Insert subrayado (no barra); sin bloque visual, marcas ni lo demás de `vimedit` «No soportado»; yank sin portapapeles del sistema; registros por consola; una edición externa de más de 50 000 caracteres (o con `ctrl+r`/`ctrl+v` a medias) reinicia el motor y pierde deshacer y registros; la tui usa `App._check_bindings` y `TextArea._end_mouse_selection` (privadas de Textual 8.2.8: revisar al subir de versión).
- **Pendiente:** verificar a mano `alt+v` y `alt+shift+r` en kitty+tmux. Caso real: `test_tui_flows_vim` (fuera del humo).

## Vim fuera del editor, foco visible y árbol ocultable (pedido tras usar el modo vim)
**Estado: HECHO en `tui` (2026-11-25)** sin Docker, sin stage ni commit (`vim_nav.py`, `panel_focus.py`, `sidebar.py`; detalle y teclas en `services/tui/README.md`: «Foco visible y saltos entre paneles», «Ocultar el árbol» y «Teclas vim por panel»; pruebas en `tests/test_tui_vim_panels.py`).
- Árbol en modo vim: escribir no busca; `j k h l`, `gg G`, `ctrl+d ctrl+u`, contadores, `o`; `/` o `ctrl+f` buscan, `Enter` vuelve al árbol y `n N` recorren. En modo normal sigue igual.
- Foco visible en los dos modos: borde fino de acento (ambiente en el editor), `tab` sin parar en divisores ni barras de pestañas y `▌` en la cabecera; `alt+h/j/k/l` saltan entre paneles (se descartó `ctrl+w` como prefijo: ya cierra la pestaña).
- Cuadrículas en modo vim: movimiento, `y`/`yy`, `s` ordenar, `i a enter u dd o` en datos.
- Árbol ocultable: icono `⇤` en su cabecera, menú, paleta y `ctrl+b`; tira `⇥` para mostrarlo; se recuerda en `layout.toml`.
- Arreglados: `alt+shift+r` bajo tmux (llegaba como `alt+R`); pendientes del grid que se perdían sin preguntar al salir (producción, `restore = false`) o al cerrar una pestaña sin cargar; `theme.toml` inválido reactivaba `restore`.
- **Pendiente:** probar a mano `alt+h/j/k/l`, `alt+shift+r` y los clics en `⇤`/`⇥` en kitty+tmux.

**Temas (HECHO en el stage, 2026-11-25; cerrado, no se tocan más).** El contenido se pintaba con el escalón claro de Textual (mocha `#313244` en lugar de `#1e1e2e`): ahora cada tema usa su fondo original, con árbol más oscuro. Sintaxis propia en Dracula, Tokyo Night, Nord y Gruvbox, y números SQL con su color.

## P7. Selección múltiple en las cuadrículas y copia con formato por defecto (pedido por Jesús)
**Estado: HECHO (2026-11-26)**, las dos entregas (`grid_select.py`, `grid_copy.py`, `grid_stats.py`, `render_selection` en `export`, `filter_condition` en `session`, `[copy]` en `theme.toml`; `test_tui_grid_copy.py`, `test_tui_grid_blocks.py` y el caso real `test_tui_flows_grid_copy`). **Pendiente:** probar a mano en kitty `ctrl`+clic, `shift`+clic (kitty lo usa para su propia selección), el arrastre y `alt`+clic en el encabezado.

Hoy solo se copia una celda, una fila o una columna. Falta seleccionar un conjunto, como en DataGrip (selección rectangular y «Copiar con el extractor de datos», formato CSV o JSON), en los resultados del editor y en la cuadrícula de una tabla.

**Selección**
- Rectángulo con `shift`+flechas, `shift`+clic y arrastre del ratón; `ctrl+a` todo lo cargado; `esc` limpia.
- Fila completa con clic en el número de fila (nueva columna de numeración); columna completa con `alt`+clic en el encabezado (el clic simple sigue ordenando).
- `ctrl`+clic suma celdas o filas no contiguas (segundo paso).
- En modo vim: `v`, `V` y `ctrl+v` entran en selección (celda, fila, bloque), `h j k l` la extienden, `y` copia y `esc` sale; `yy` sigue copiando la fila.
- La selección se resalta con color del tema y la barra muestra el contador («7 filas × 6 columnas»), y suma, promedio, mínimo y máximo si las celdas son numéricas.

**Formato por defecto**
- Opciones: CSV, TSV, JSON, NDJSON, Markdown y `INSERT` SQL (y su equivalente en Mongo).
- Selector visible en la barra de la cuadrícula y de resultados («CSV ▾»), como DataGrip; se guarda en `theme.toml` (`[copy] format`, `headers = true|false`, representación de NULL).
- `ctrl+c` copia la selección (o la celda si no hay selección) con el formato por defecto. Menú de clic derecho: «Copiar (CSV)», «Copiar como…» (sin cambiar el predeterminado), «Cambiar formato…», «Copiar suma» y, en tabla editable, «Poner NULL» y «Borrar filas» sobre la selección.
- `c` y `C` siguen copiando celda y fila.

**Técnica**
- El `DataTable` de Textual no admite selección múltiple: una subclase propia guarda los rectángulos y repinta solo las celdas visibles, sin cambiar anchos ni alturas (los clics dependen de posiciones estables).
- La serialización reutiliza `services/export` (mismo escapado que exportar); se amplía allí con TSV, Markdown e `INSERT` con pruebas. El `INSERT` usa el citado de `session` y el constructor de `preview_edits`, nunca texto armado en la tui.
- El portapapeles usa la ruta actual (`tmux load-buffer -w` u OSC 52), con tope de tamaño (≈5 MB o 100 000 celdas) y aviso claro; solo copia lo cargado y avisa si quedan páginas. Nada de lo copiado se registra en historial ni logs.
- El filtro por selección (`WHERE col IN (...)`) y las celdas no contiguas quedan para el segundo paso.

**Aceptación y pruebas (las indispensables)**
- Arrastrar 7 filas × 6 columnas copia exactamente esas celdas en el formato elegido, con y sin encabezados, con NULL y textos con comas, comillas y saltos de línea bien escapados.
- Cambiar el formato por defecto se recuerda al reabrir; JSON copiado es válido; selección en modo vim equivalente.
- Selección grande no congela la interfaz; el portapapeles bajo tmux recibe el texto (eval real).
- Orden de entrega: primero rectángulo, filas, columnas, `ctrl+c` y formato por defecto; luego no contiguas, agregados, filtrar y operaciones sobre la selección.

## P8. Indicador del modo vim abajo a la derecha (pedido por Jesús)
**Estado: HECHO (2026-11-26)** (`vim_footer.py`; `test_tui_vim.py` y el caso real `test_tui_flows_vim`). Sin tocar el tema: usa variables que ya existían.

Pedido original: mover el modo de la barra de contexto a la esquina inferior derecha, justo a la izquierda de `^p palette`.

- Solo en modo vim; en modo normal no ocupa espacio. Muestra NORMAL, INSERT, VISUAL, V-LINE, REPLACE y la línea `:` o el aviso corto que hoy comparta ese sitio.
- Color por modo (con los colores del tema, contraste 4.5:1), ancho fijo para que el pie no se mueva al cambiar de modo.
- La barra de contexto deja de mostrarlo. En terminales angostas el indicador tiene prioridad sobre las ayudas de teclas.
- Pruebas: posición junto a `palette`, cambio de texto al pasar de Normal a Insert, ausente en modo normal y sin saltos a 60 columnas.

## Diferido
- `Tx` manual.

---
# Estado (2026-11-26)

Hechos el segundo paso de P7, P2b, P3 y P4, con el CI corregido en `2fa8342` y `b954582`. Decidido por Jesús: base por consola con `USE` antes de ejecutar (en PostgreSQL avisa y no ejecuta); «Ejecutar»/«Detener» como zona de la barra de contexto; los tiempos de `Tx` quedan diferidos con la transacción manual.

Las notas «eval real pendiente» de P1 a P6 ya tienen al menos un caso en `scripts/evals/e2e/test_tui_flows_eval.py`; no se ha cotejado cada lista de aceptación.

Corregido (2026-11-27): el `interval` de PostgreSQL llega como el texto del servidor (antes `1 year 2 mons` se veía `10200:00:00`). Las cuadrículas muestran los datos literales: un salto real sale `↵`, un tabulador `⇥` y un `\n` escrito sigue como texto. Antes los corchetes de un dato se leían como formato (`a[/]b` cerraba la aplicación) y los controles de terminal llegaban a la pantalla.

Corregido (2026-11-30): en PostgreSQL, `json`, `jsonb` y los arreglos llegan como el texto del servidor (antes se veían y copiaban como `{'a': 1}`, «Copiar como INSERT» no era válido y un decimal largo de `jsonb` se redondeaba). «Duplicar fila como nueva» vuelve a funcionar (fallaba con `AttributeError`). El CI usa `checkout@v7` y `setup-uv@v10.4.0`.

Defectos conocidos, sin corregir:
- En una celda NULL o en una fila nueva, `integer[]`, `numeric[]` y `boolean[]` se validan como un número o booleano suelto y rechazan `{1,2}` (`edit_model.kind_of` en `services/tui`).
- En un resultado de consulta, un arreglo de enums muestra como tipo su número interno.
- El editor de celda es de una línea y muestra juntas las partes de un valor con saltos; el valor se conserva.

## Pendientes tuyos
- Verificar en kitty con tmux: `alt+v`, `alt+shift+r`, `alt+h/j/k/l`, `alt+c`, `alt+0`, `ctrl+alt+←/→`, `ctrl+alt+shift+←/→`, `ctrl`+clic, los clics en `⇤`/`⇥`, `shift`+flechas, `shift`+clic, arrastre, `alt`+clic en un encabezado y `ctrl+c` en una cuadrícula.
- Decidir licencia y visibilidad del repo; revisar el CI de GitHub y probar en Mac.
