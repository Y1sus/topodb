# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# CLI del importador: ensayo en seco por defecto, --apply escribe en el directorio de config.
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tdb_config import ConfigError, default_config_dir

from tdb_importer.apply import apply_import
from tdb_importer.datagrip import LOCAL_DEFAULT, import_datagrip
from tdb_importer.errors import ImporterError
from tdb_importer.report import to_json, to_text


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="topodb-import", description="Importa conexiones de DataGrip")
    p.add_argument("--idea-dir", type=Path, required=True, help="directorio .idea del proyecto")
    p.add_argument("--ssh-configs", type=Path, help="sshConfigs.xml global de DataGrip")
    p.add_argument("--local-file", default=LOCAL_DEFAULT, help="variante de dataSources.local")
    p.add_argument("--config-dir", type=Path, help="directorio de config de tdb")
    p.add_argument("--apply", action="store_true", help="escribe (por defecto, ensayo en seco)")
    p.add_argument("--merge", action="store_true", help="agrega a un connections.toml existente")
    p.add_argument("--no-policies", action="store_true", help="no crea policies.toml")
    p.add_argument("--json", action="store_true", help="salida JSON")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = import_datagrip(
            args.idea_dir, ssh_configs=args.ssh_configs, local_file=args.local_file
        )
        applied = None
        if args.apply:
            applied = apply_import(
                result,
                args.config_dir or default_config_dir(),
                merge=args.merge,
                write_policies=not args.no_policies,
            )
    except (ImporterError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(to_json(result.report, applied), ensure_ascii=False, indent=2))
    else:
        print(to_text(result.report, applied))
    return 0
