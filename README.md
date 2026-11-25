<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Presentación de topodb: instalación, primer uso y mapa de la documentación. -->
# topodb

**Tu base de datos, en la terminal.** topodb cava el túnel SSH hasta ella y te deja trabajar con cuidado: gestor de bases de datos (MySQL 8, MariaDB, PostgreSQL y MongoDB) con túneles SSH, guardia de sentencias por ambiente, historial, exportación, diff de esquema y autocompletado.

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
# Opcional: importar tus conexiones de DataGrip (ensayo en seco por defecto)
topodb-import --idea-dir ~/DataGripProjects/<proyecto>/.idea --config-dir ~/.config/tdb
topodb-import --idea-dir ~/DataGripProjects/<proyecto>/.idea --config-dir ~/.config/tdb --apply
topodb
```

Guía completa (atajos, políticas, kitty y tmux): [docs/USO.md](docs/USO.md) y [docs/terminal.md](docs/terminal.md). Diseño: [docs/PLAN.md](docs/PLAN.md).

## Desarrollo

```sh
uv sync
scripts/gate.sh            # ruff + pruebas, ~12 s (hook pre-commit)
scripts/gate.sh --full     # añade evals aleatorios y tiempos (hook pre-push)
scripts/evals/run_evals.sh # evals con servidores reales en Docker, ~6 min
scripts/install_check.sh   # instalación limpia desde el wheel
```

Un servicio por carpeta en `services/<nombre>/` con `src/`, `tests/`, `evals/` y `README.md`; se comunican solo por `contracts/`.

## Nombre y rutas

El comando es `topodb` (y `topodb-import`). Por compatibilidad, la configuración, el historial y el estado siguen en `~/.config/tdb`, `~/.local/share/tdb` y `~/.local/state/tdb`.
