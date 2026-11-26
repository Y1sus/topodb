# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Prueba estructural: la tui solo importa paquetes tdb permitidos y Textual/stdlib.
import ast
from pathlib import Path

SRC = Path(__file__).parents[1] / "src" / "tdb_tui"
FORBIDDEN = {"tdb_driver", "tdb_guard", "tdb_sqlparse", "tdb_tunnel", "tdb_secrets"}
ALLOWED_TDB = {
    "tdb_contracts",
    "tdb_config",
    "tdb_session",
    "tdb_history",
    "tdb_export",
    "tdb_schemadiff",
    "tdb_completion",
    "tdb_importer",  # solo depende de contracts y config
    "tdb_vimedit",  # motor puro del modo vim: sin Textual ni E/S
    "tdb_tui",
}


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods.add(node.module)
        elif isinstance(node, ast.Call) and getattr(node.func, "id", "") == "__import__":
            mods.add(ast.unparse(node.args[0]).strip("'\""))
        elif isinstance(node, ast.Call) and ast.unparse(node.func).endswith("import_module"):
            mods.add(ast.unparse(node.args[0]).strip("'\""))
    return mods


def test_hay_fuentes_que_revisar():
    assert len(list(SRC.glob("*.py"))) >= 8


def test_tui_no_importa_driver_guard_sqlparse_tunnel_ni_secrets():
    offenders = {}
    for path in SRC.rglob("*.py"):
        bad = {m for m in imported_modules(path) if m.split(".")[0] in FORBIDDEN}
        if bad:
            offenders[path.name] = sorted(bad)
    assert offenders == {}


def test_los_unicos_paquetes_tdb_importados_son_los_permitidos():
    for path in SRC.rglob("*.py"):
        tdb = {m.split(".")[0] for m in imported_modules(path) if m.startswith("tdb_")}
        assert tdb <= ALLOWED_TDB, (path.name, tdb - ALLOWED_TDB)


def test_la_tui_no_ejecuta_sql_ni_usa_sockets():
    for path in SRC.rglob("*.py"):
        mods = imported_modules(path)
        assert not mods & {"pymysql", "psycopg", "sqlglot", "socket", "sqlite3"}, path.name
