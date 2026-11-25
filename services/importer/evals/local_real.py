# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Verificación local contra los archivos reales de DataGrip: imprime solo conteos y OK/FALLA.
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))
sys.path.insert(0, str(HERE.parents[1] / "config" / "src"))

from tdb_importer import ImporterError, import_datagrip  # noqa: E402
from tdb_importer.datagrip import find_ssh_configs  # noqa: E402

DEFAULT_IDEA = Path.home() / "DataGripProjects" / "datagrip-lion" / ".idea"
EXPECTED = {
    "conexiones": 30,
    "mysql": 25,
    "postgresql": 4,
    "mariadb": 1,
    "Local": 17,
    "Develop": 7,
    "Production": 6,
    "con túnel": 13,
}


def measure(idea: Path, ssh: Path | None, local_file: str) -> dict[str, int]:
    res = import_datagrip(idea, ssh_configs=ssh, local_file=local_file)
    engines = Counter(i.engine for i in res.report.imported)
    groups = Counter(i.group for i in res.report.imported)
    got = {
        "conexiones": len(res.connections),
        "mysql": engines["mysql"],
        "postgresql": engines["postgresql"],
        "mariadb": engines["mariadb"],
        "Local": groups["Local"],
        "Develop": groups["Develop"],
        "Production": groups["Production"],
        "con túnel": sum(i.has_tunnel for i in res.report.imported),
    }
    got["saltadas"] = len(res.report.skipped)
    got["advertencias"] = len(res.report.warnings)
    got["remarks"] = res.report.remarks_count
    return got


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Importa los archivos reales y afirma conteos")
    p.add_argument("--idea-dir", type=Path, default=DEFAULT_IDEA)
    p.add_argument("--ssh-configs", type=Path, default=None)
    p.add_argument("--local-file", default="dataSources.local.xml")
    args = p.parse_args(argv)
    ssh = args.ssh_configs or find_ssh_configs()
    if not (args.idea_dir / "dataSources.xml").exists():
        print("OMITIDO: no hay archivos reales de DataGrip en las rutas indicadas")
        return 0
    try:
        got = measure(args.idea_dir, ssh, args.local_file)
    except ImporterError as exc:
        print(f"FALLA: {exc}")
        return 1
    ok = True
    for key, want in EXPECTED.items():
        status = "OK" if got[key] == want else "FALLA"
        ok &= got[key] == want
        print(f"{key}: {got[key]} (esperado {want}) {status}")
    for key in ("saltadas", "advertencias", "remarks"):
        print(f"{key}: {got[key]}")
    print("RESULTADO:", "OK" if ok else "FALLA")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
