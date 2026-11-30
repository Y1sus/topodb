# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Prueba estructural: la tui solo importa paquetes tdb permitidos y Textual/stdlib.
import ast
import inspect
from pathlib import Path

from tdb_tui.app import TdbApp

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


def test_ningun_mixin_de_la_app_tapa_un_metodo_de_otro():
    owners: dict[str, list[str]] = {}
    for cls in TdbApp.__mro__:
        if cls.__module__.startswith("tdb_tui"):
            for name, value in vars(cls).items():
                if inspect.isfunction(value) and not name.startswith("__"):
                    owners.setdefault(name, []).append(cls.__name__)
    assert {name: found for name, found in owners.items() if len(found) > 1} == {}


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


GRID_ADDERS = {"add_row", "add_column", "add_columns"}


def text_builders() -> set[str]:
    """Nombres de las funciones de la tui anotadas `-> Text`, más el propio `Text`."""
    found = {"Text", "Text.assemble"}
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef) and isinstance(node.returns, ast.Name):
                if node.returns.id == "Text":
                    found.add(node.name)
    return found


def is_wrapped(node: ast.expr, builders: set[str]) -> bool:
    """El argumento es un `Text` (o una constante sin `[`): `DataTable` no lo trata como marcado."""
    if isinstance(node, ast.Constant):
        return "[" not in str(node.value)
    if isinstance(node, ast.Starred):
        return is_wrapped(node.value, builders)
    if isinstance(node, (ast.GeneratorExp, ast.ListComp)):
        return is_wrapped(node.elt, builders)
    if isinstance(node, ast.IfExp):
        return is_wrapped(node.body, builders) and is_wrapped(node.orelse, builders)
    if isinstance(node, ast.Call):
        name = ast.unparse(node.func)
        return name in builders or name.removeprefix("self.") in builders
    return False


def unwrapped_cells(source: str, builders: set[str]) -> list[int]:
    """Líneas que pasan algo sin envolver a las filas o columnas de una cuadrícula.

    `label=` de las filas queda fuera: es el número de fila o `+`.
    """
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in GRID_ADDERS
        and not all(is_wrapped(arg, builders) for arg in node.args)
    ]


def test_las_cuadriculas_nunca_reciben_texto_sin_envolver():
    builders = text_builders()
    offenders = {
        path.name: lines
        for path in SRC.rglob("*.py")
        if (lines := unwrapped_cells(path.read_text(encoding="utf-8"), builders))
    }
    assert offenders == {}
    bad = ("t.add_row(value)", "t.add_row(*row)", "t.add_columns(*[c.name for c in cols])")
    assert all(unwrapped_cells(code, builders) for code in bad)
    good = ("t.add_row(*(Text(v) for v in row))", "t.add_column(' ')")
    assert not any(unwrapped_cells(code, builders) for code in good)
