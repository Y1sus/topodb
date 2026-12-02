<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Lo que queda por hacer o verificar. Lo ya entregado está en los README de cada servicio y en git. -->
# Próximo

Las fases 1 a 6 y 5b, y los puntos P0 a P8, el modo vim y el árbol ocultable están hechos. Trabajo nuevo: pedirlo a Jesús. El tema visual no se toca.

## Sin desarrollar
- Transacción manual (`Tx`) y los tiempos de `Tx` (diferido).
- Editor de celda de varias líneas: el actual es de una línea y muestra juntas las partes de un valor con saltos; el valor se conserva.

## Sin aprobar
- Confirmar `ctrl+w` en una consola con texto.
- Avance de página con otro atajo (el teclado no tiene PageUp ni PageDown).
- Mención del resalte de la sentencia en `f1`, más allá de la nota actual.

## Límites conocidos
- Buscador del árbol: conexiones y bases sin coincidencias quedan visibles y colapsadas; en PostgreSQL `alt+l` carga hasta 15 esquemas y sus tablas.
- Importar desde la tui: si el grupo de DataGrip no tiene ambiente y política en un `policies.toml` ya existente, el ensayo avisa y «Aplicar» queda deshabilitado.
- Sesión recordada: nada conecta solo al reabrir.
- Modo vim: cursor de Insert subrayado; sin bloque visual, marcas ni lo demás de `vimedit` «No soportado»; yank sin portapapeles del sistema; registros por consola; una edición externa de más de 50 000 caracteres (o con `ctrl+r`/`ctrl+v` a medias) reinicia el motor y pierde deshacer y registros.
- Funciones privadas de Textual 8.2.8, a revisar al subir de versión: `App._check_bindings` y `TextArea._end_mouse_selection` (tui); `app._running` y `Animator` (`tests/pilot_guard.py`).

## Pruebas pendientes
- Las listas de aceptación de P1 a P6 tienen al menos un caso real en `scripts/evals/e2e/test_tui_flows_eval.py`; no se han cotejado una por una.
- Sesión recordada (P3), caso completo en la tui real con MySQL: 3 consolas (una en producción con texto), 2 tablas con filtros y página 2 y el árbol con una base expandida; salir con `ctrl+q`; comprobar `session.toml` (0600, sin el texto de producción); reabrir y ver todo sin conexiones (cero sesiones al servidor); ejecutar desde una consola (conecta y la base guardada queda activa con `USE`); «Cargar datos» muestra las filas y la página correctas; un archivo corrupto cae limpio con aviso.
- Cuadrícula editable (P5), un caso corto por motor: editar una celda, vista previa, enviar y comprobar en el servidor; un insert y un delete en la misma pasada; un conflicto (otro cliente borra la fila) con `EditFailed`, rollback y pendientes intactos; ambiente con `confirm_typing_name`; ambiente `read_only` sin botones; tabla sin clave primaria y vista de solo lectura; MongoDB por `_id` con un campo anidado de solo lectura y claves no texto (ObjectId, fecha, decimal). También cancelar con `esc` un envío lento y reabrir con pendientes.
- Gestor de conexiones (P6): todo formulario válido produce un `connections.toml` que `load_dir` acepta y uno inválido no se guarda; la contraseña no aparece en archivos, historial ni logs; edición concurrente con el bloqueo de archivo; clics con posiciones estables; en la tui real, crear, probar, conectar, editar, reconectar y borrar, con un caso por túnel ssh y uno con TLS; sabotajes.
- Intermitentes sin reproducir desde el 2026-11-26: `rapid_loads[postgresql]` y `rotated_stored_password[mariadb]`.

## Pendientes tuyos
- Verificar en kitty con tmux: `alt+v`, `alt+shift+r`, `alt+h/j/k/l`, `alt+c`, `alt+0`, `ctrl+0`, `ctrl+alt+←/→`, `ctrl+alt+shift+←/→`, `ctrl`+clic, los clics en `⇤`/`⇥`, `shift`+flechas, `shift`+clic, arrastre, `alt`+clic en un encabezado y `ctrl+c` en una cuadrícula.
- Cerrar la ventana de la terminal (SIGHUP) y reabrir para comprobar la sesión recordada.
- Mac: `ctrl+enter` (ver `docs/terminal.md`), `cmd+enter` y el resto.
- Decidir licencia y visibilidad del repo.
