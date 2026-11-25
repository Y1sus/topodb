# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Punto de entrada: python -m tdb_tui [--config-dir DIR] [--export-dir DIR].
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _bootstrap_paths() -> None:
    """Sin paquete instalado: añade los src hermanos del repo si existen."""
    here = Path(__file__).resolve()
    repo = here.parents[4]
    for sub in (repo / "contracts" / "src", *sorted((repo / "services").glob("*/src"))):
        if sub.is_dir() and str(sub) not in sys.path:
            sys.path.append(str(sub))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="topodb", description="Gestor de bases de datos en terminal"
    )
    parser.add_argument(
        "--config-dir", type=Path, help="directorio con connections.toml y policies.toml"
    )
    parser.add_argument("--export-dir", type=Path, help="directorio de exportaciones CSV/JSON")
    parser.add_argument(
        "--probe-keys", action="store_true", help="muestra los bytes de cada tecla y sale con q"
    )
    args = parser.parse_args(argv)
    _bootstrap_paths()
    if args.probe_keys:
        from tdb_tui import probe  # noqa: PLC0415

        return probe.run()
    from tdb_tui import terminal_keys  # noqa: PLC0415
    from tdb_tui.app import TdbApp  # noqa: PLC0415

    terminal_keys.install()
    terminal_keys.request_extended_keys()
    try:
        TdbApp(config_path=args.config_dir, export_dir=args.export_dir).run()
    finally:
        terminal_keys.release_extended_keys()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
