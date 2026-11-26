<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Presentación de topodb: instalación, primer uso y mapa de la documentación. -->
# topodb

**Tu base de datos, en la terminal.** topodb cava el túnel SSH hasta ella y te deja trabajar con cuidado: gestor de bases de datos (MySQL 8, MariaDB, PostgreSQL y MongoDB) con túneles SSH, guardia de sentencias por ambiente, historial, exportación, diff de esquema y autocompletado.

## Qué trae

- **Conexiones:** MySQL 8, MariaDB, PostgreSQL y MongoDB, con túneles ssh (IPv6, saltos), proxy SOCKS5 con autenticación, TLS (`required`, `verify_ca`, `verify_full`) y `authSource` de Mongo. Gestor de conexiones dentro de la interfaz (`alt+c`) con formulario por pestañas, «Probar conexión», contraseñas en el llavero, ambientes y políticas, y copia `.bak`.
- **Seguridad:** un guard que falla cerrado decide por ambiente (permitir, confirmar, escribir el nombre exacto o bloquear), con `read_only` y confirmación antes de enviar. Mongo se analiza con un parser propio sin evaluar JavaScript.
- **Navegar:** árbol de bases, esquemas, tablas y vistas con carga perezosa; buscador al escribir (también difuso); menús con clic derecho; paneles redimensionables y panel de datos de tabla a la derecha del editor.
- **Editar datos:** grid editable con vista previa del SQL, `Submit` y `Revert`, envío cancelable con `esc`, pendientes que sobreviven al reinicio (fuera de producción), solo lectura sin clave o en `read_only`.
- **Modo vim:** opcional en el editor (`alt+v`), con `:w`, `:q`, `:wq` y `:run`.
- **Ejecutar:** resalte opcional de la sentencia, marcas ✓ ✗ ⊘ ⚠ 🛡 con tiempo en cada línea (`alt+n`/`alt+p` saltan entre errores y advertencias, `alt+i` da el detalle), barra de actividad, `esc` cancela en el servidor, historial buscable, `EXPLAIN`, exportación en streaming (csv, json, ndjson) y comparación de esquemas.
- **Seleccionar y copiar:** bloques contiguos o no (arrastre, `shift`, `ctrl`+clic, modo vim) con suma y promedio; copia en CSV, TSV, JSON, NDJSON, Markdown o `INSERT`; filtrar, poner NULL o borrar sobre la selección.
- **Base por consola** y pestañas reordenables.
- **Comodidad:** autocompletado, pestañas con el color del ambiente, marcador de la conexión y base en uso en el árbol (`◉`, `●`), centro de notificaciones (`f10`) con tiempos y posición configurables, restauración de la sesión al reabrir, tema Catppuccin y atajos personalizables.

## Instalar

Requiere Python 3.12 o superior y `ssh` en el PATH.

```sh
uv tool install .            # o: pipx install .
topodb --help
```

Desde el repositorio, sin instalar: `./services/tui/run.sh`.

Las contraseñas viven en el llavero del sistema (Secret Service en Linux, Keychain en Mac), nunca en archivos.

## Primer uso

```sh
# Opcional: importar tus conexiones de DataGrip (ensayo en seco por defecto).
# También desde la interfaz: alt+c > «Importar DataGrip…».
topodb-import --idea-dir ~/DataGripProjects/<proyecto>/.idea --config-dir ~/.config/tdb
topodb-import --idea-dir ~/DataGripProjects/<proyecto>/.idea --config-dir ~/.config/tdb --apply
topodb
```

Guía completa (conexiones, árbol, edición de datos, políticas, atajos y solución de problemas): [docs/USO.md](docs/USO.md). Kitty y tmux: [docs/terminal.md](docs/terminal.md). Diseño: [docs/PLAN.md](docs/PLAN.md).

## Desarrollo

```sh
uv sync
scripts/gate.sh            # lint + pruebas de lo que cambió (hook pre-commit)
scripts/gate.sh --all      # todas las pruebas rápidas
scripts/gate.sh --full     # añade evals aleatorios y tiempos (hook pre-push)
scripts/evals/run_evals.sh # evals con servidores reales en Docker (humo; --changed, --all, --full)
scripts/install_check.sh   # instalación limpia desde el wheel
```

Detalle de los modos: [Pruebas y desarrollo](docs/USO.md#pruebas-y-desarrollo). Un servicio por carpeta en `services/<nombre>/` con `src/`, `tests/`, `evals/` y `README.md`; se comunican solo por `contracts/`.

## Nombre y rutas

El comando es `topodb` (y `topodb-import`). Por compatibilidad, la configuración, el historial y el estado siguen en `~/.config/tdb`, `~/.local/share/tdb` y `~/.local/state/tdb`.
