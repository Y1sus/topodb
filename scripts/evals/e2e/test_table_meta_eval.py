# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de metadatos de tabla (Fase 7.3): table_info, table_ddl, select y count en los 4 motores.
# ruff: noqa: E501, S608, S106
from __future__ import annotations

import dataclasses
import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest

pytest.importorskip("tdb_session")
from mongo_eval_helpers import LOCAL_ENV, OPEN, direct_conn, open_mongo_session  # noqa: E402
from table_eval_helpers import (  # noqa: E402
    AUTO,
    AUTO_ROWS,
    BULK,
    BULK_N,
    COMP,
    HOSTILE_COL,
    HOSTILE_COMP,
    HOSTILE_N,
    HOSTILE_ROWS,
    N_ROWS,
    PARENT,
    PROD_ENV,
    PROD_POLICY,
    ROWS,
    SQL_ENGINES,
    VIEW,
    bulk_statements,
    exec_all,
    full_teardown_statements,
    hostile_values,
    open_sql,
    q,
    row_values,
    rows_of,
    run_text,
    seeded_tables,
    setup_statements,
    truth,
)
from tdb_contracts import Action, Risk  # noqa: E402
from tdb_session import DatabaseError, RunStatus, Scope, StatementFinished  # noqa: E402

pytestmark = pytest.mark.eval

COPY_SCHEMA = "t73_copy"


class Audit:
    """Cuenta comprobaciones y guarda cada violación con su evidencia mínima."""

    def __init__(self) -> None:
        self.checks = 0
        self.violations: list[str] = []

    def check(self, cond: Any, label: str, detail: Any = "") -> bool:
        self.checks += 1
        if not cond:
            self.violations.append(f"{label}: {detail}")
        return bool(cond)

    def rejects(self, fn: Callable[[], Any], label: str) -> None:
        """Comprueba que `fn` lanza ValueError; si no, es una violación (no un fallo de pytest)."""
        try:
            out = fn()
        except ValueError:
            self.check(True, label)
        else:
            self.check(False, f"{label}: no se rechazó", out)

    def metrics(self) -> dict[str, float]:
        for line in self.violations[:15]:
            print(f"[violacion] {line}")
        return {"checks": self.checks, "violations": len(self.violations)}


def hard(min_checks: int, **extra: tuple[str, float]) -> dict[str, tuple[str, float]]:
    return {"checks": (">=", min_checks), "violations": ("==", 0), **extra}


# ------------------------------------------------------------------- sembrado


class Env:
    """Sesión de eval con el esquema t73_ sembrado y una función de consulta de verificación."""

    def __init__(self, engine: str, session: Any) -> None:
        self.engine, self.s = engine, session

    def rows(self, text: str) -> list[tuple]:
        return rows_of(self.s, text)

    def reseed(self) -> None:
        exec_all(self.s, full_teardown_statements(self.engine))
        exec_all(self.s, setup_statements(self.engine))
        a = ", ".join(
            f"('{name}', {n}.5, {'NULL' if n > 1 else repr('2026-01-01')}, "
            f"{(n if n < 3 else 'NULL')})"
            for n, name in AUTO_ROWS
        )
        exec_all(self.s, [f"INSERT INTO {AUTO} (name, price, born, parent_id) VALUES {a}"])

    def cleanup(self) -> None:
        pg = self.engine == "postgresql"
        extra = [
            f"DROP VIEW IF EXISTS {DZV}",
            f"DROP VIEW IF EXISTS {V_TWO}",
            f"DROP TABLE IF EXISTS {DZ}",
            f"DROP TABLE IF EXISTS {q(self.engine, DZ_HOSTILE)}",
            f"DROP TABLE IF EXISTS {q(self.engine, BULK)}",
            *(
                [
                    f"DROP MATERIALIZED VIEW IF EXISTS {MV}",
                    f"DROP SCHEMA IF EXISTS {SCH} CASCADE",
                    f"DROP SCHEMA IF EXISTS {q(self.engine, SCH_HOSTILE)} CASCADE",
                ]
                if pg
                else [f"DROP VIEW IF EXISTS {q(self.engine, V_HOSTILE)}"]
            ),
        ]
        for stmt in [*extra, *full_teardown_statements(self.engine)]:
            run_text(self.s, stmt)


@pytest.fixture
def env(request: pytest.FixtureRequest, make_conn: Any, eval_env: Any, sql: Any) -> Any:
    engine = request.node.callspec.params["engine"]
    session = open_sql(engine, make_conn, eval_env, sql.password, tag="t73meta")
    e = Env(engine, session)
    extra: list[Any] = []

    def open_extra(environment: Any, policy: Any) -> Any:
        other = open_sql(
            engine, make_conn, eval_env, sql.password, env=environment, policy=policy, tag="t73prod"
        )
        extra.append(other)
        return other

    e.open_extra = open_extra
    e.reseed()
    yield e
    try:
        e.cleanup()
    finally:
        for other in extra:
            other.close()
        session.close()


# ------------------------------------------------------------ table_info


def norm_info(info: Any) -> tuple:
    return (
        info.kind,
        tuple((c.name, c.type_name, c.nullable, c.default, c.extra) for c in info.columns),
        tuple(info.primary_key),
        tuple((i.name, tuple(i.columns), i.unique) for i in info.indexes),
        tuple(
            (f.name, tuple(f.columns), f.ref_table, tuple(f.ref_columns), f.on_delete, f.on_update)
            for f in info.foreign_keys
        ),
    )


def column_class(extra: str) -> str:
    if "auto_increment" in extra:
        return "auto"
    if extra.startswith("identity"):
        return extra
    return "generated" if extra.endswith("generated stored") else ""


def compare_info(a: Audit, label: str, engine: str, info: Any, t: Any) -> None:
    a.check(
        [(c.name, c.nullable, c.type_name) for c in info.columns] == list(t.columns),
        f"{label} columnas",
        ([(c.name, c.nullable, c.type_name) for c in info.columns], t.columns),
    )
    a.check(
        tuple(info.primary_key) == t.primary_key, f"{label} PK", (info.primary_key, t.primary_key)
    )
    uniq = tuple(sorted((i.name, tuple(i.columns)) for i in info.indexes if i.unique))
    plain = tuple(sorted((i.name, tuple(i.columns)) for i in info.indexes if not i.unique))
    a.check(uniq == t.unique_indexes, f"{label} índices únicos", (uniq, t.unique_indexes))
    a.check(plain == t.plain_indexes, f"{label} índices no únicos", (plain, t.plain_indexes))
    fks = tuple(
        sorted(
            (f.name, tuple(f.columns), f.ref_table, tuple(f.ref_columns), f.on_delete, f.on_update)
            for f in info.foreign_keys
        )
    )
    a.check(fks == t.foreign_keys, f"{label} claves foráneas", (fks, t.foreign_keys))
    got = tuple((c.name, c.default, column_class(c.extra)) for c in info.columns)
    a.check(got == t.col_meta, f"{label} default y clase de columna", (got, t.col_meta))


def scenario_info(env: Env) -> Audit:
    a = Audit()
    s, engine = env.s, env.engine
    names = [*seeded_tables(engine), VIEW]
    for name in names:
        info = s.table_info(name)
        t = truth(engine, env.rows, name)
        compare_info(a, name, engine, info, t)
        is_view = name == VIEW
        a.check(info.kind == ("view" if is_view else "table"), f"{name} kind", info.kind)
        a.check(info.is_view == is_view, f"{name} is_view", info.is_view)
        a.check(info.name == name, f"{name} nombre", info.name)
        if is_view:
            a.check(
                not info.primary_key and not info.indexes and not info.foreign_keys,
                f"{name} vista sin claves ni índices",
                norm_info(info),
            )
    auto = s.table_info(AUTO)
    extras = {c.name: c.extra for c in auto.columns}
    if engine == "postgresql":
        a.check(extras["id"] == "identity by default", "auto identity", extras)
    else:
        a.check(extras["id"] == "auto_increment", "auto_increment", extras)
    a.check(extras["len"] == "generated stored", "columna generada", extras)
    a.check(
        [i.name for i in auto.indexes if i.unique].count("uk_t73_name_len") == 1, "único compuesto"
    )
    if engine != "mariadb":
        a.check(
            any(c.startswith("(") for i in auto.indexes for c in i.columns), "índice de expresión"
        )
    hostile = s.table_info(HOSTILE_COMP)
    a.check(HOSTILE_COL in [c.name for c in hostile.columns], "columna hostil", hostile.columns)
    a.check(
        tuple(hostile.primary_key) == ("id", HOSTILE_COL),
        "PK compuesta hostil",
        hostile.primary_key,
    )
    # tabla inexistente: error claro y la sesión sigue sirviendo
    try:
        s.table_info("t73_no_existe_jamas")
        a.check(False, "tabla inexistente debe fallar")
    except Exception as exc:  # noqa: BLE001
        a.check(
            not isinstance(exc, (KeyboardInterrupt, SystemExit)),
            "tabla inexistente falla",
            repr(exc),
        )
    a.check(s.state.value == "ready", "sesión READY tras error", s.state)
    a.check(s.table_info(PARENT).name == PARENT, "la sesión sigue sirviendo")
    return a


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(240)
def test_table_meta_info_vs_server(engine: str, env: Env, record: Any) -> None:
    a = scenario_info(env)
    record.check(f"table_meta_info_{engine}", a.metrics(), hard(60))


# ------------------------------------------------------ list_tables / vistas


def scenario_listing(env: Env) -> Audit:
    a = Audit()
    s, engine = env.s, env.engine
    if engine == "postgresql":
        base = "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        views = "SELECT viewname FROM pg_views WHERE schemaname = current_schema()"
    else:
        base = (
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'"
        )
        views = (
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_type = 'VIEW'"
        )
    mine = lambda names: sorted(n for n in names if n.startswith("t73_"))  # noqa: E731
    server_tables = mine(str(r[0]) for r in env.rows(base))
    server_views = mine(str(r[0]) for r in env.rows(views))
    got_tables, got_views = mine(s.list_tables()), mine(s.list_views())
    a.check(got_tables == server_tables, "list_tables", (got_tables, server_tables))
    a.check(got_views == server_views == [VIEW], "list_views", (got_views, server_views))
    a.check(sorted(got_tables) == sorted(seeded_tables(engine)), "tablas sembradas", got_tables)
    a.check(VIEW not in s.list_tables(), "la vista no sale en list_tables")
    return a


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(240)
def test_table_meta_listing(engine: str, env: Env, record: Any) -> None:
    a = scenario_listing(env)
    record.check(f"table_meta_listing_{engine}", a.metrics(), hard(4))


# ----------------------------------------------------------- select / count


Case = tuple[str, str, int, int, Callable[[tuple], bool], Callable[[tuple], Any]]


def select_cases() -> list[Case]:
    return [
        ("", "id", 10, 0, lambda r: True, lambda r: r[0]),
        ("grp = 2", "id DESC", 3, 1, lambda r: r[1] == 2, lambda r: -r[0]),
        (
            "id BETWEEN 5 AND 12",
            "label DESC",
            4,
            2,
            lambda r: 5 <= r[0] <= 12,
            lambda r: [-ord(ch) for ch in r[2]],
        ),
        (
            "grp IN (1, 3) AND id > 10",
            "grp, id DESC",
            100,
            0,
            lambda r: r[1] in (1, 3) and r[0] > 10,
            lambda r: (r[1], -r[0]),
        ),
        ("", "id", 5, 24, lambda r: True, lambda r: r[0]),
        ("", "id", 5, 25, lambda r: True, lambda r: r[0]),
        ("label LIKE 'fila-1%'", "id", 20, 3, lambda r: r[2].startswith("fila-1"), lambda r: r[0]),
        ("grp = 1 -- comentario final", "id", 2, 0, lambda r: r[1] == 1, lambda r: r[0]),
        ("id = 3 /* c */ OR id = 4", "id DESC", 50, 0, lambda r: r[0] in (3, 4), lambda r: -r[0]),
        (
            "(grp = 0 AND id > 5) OR id = 1",
            "id",
            3,
            1,
            lambda r: (r[1] == 0 and r[0] > 5) or r[0] == 1,
            lambda r: r[0],
        ),
        ("id < 0", "id", 10, 0, lambda r: r[0] < 0, lambda r: r[0]),
        ("label = 'fila-07'", "", 10, 0, lambda r: r[2] == "fila-07", lambda r: r[0]),
    ]


def expected_rows(case: Case) -> list[tuple]:
    _where, _order, limit, offset, pred, key = case
    data = sorted((r for r in row_values() if pred(r)), key=key)
    return data[offset : offset + limit]


def scenario_select(env: Env) -> Audit:
    a = Audit()
    s, engine = env.s, env.engine
    for i, case in enumerate(select_cases()):
        where, order, limit, offset = case[:4]
        text = s.select_table_sql(ROWS, where=where, order_by=order, limit=limit, offset=offset)
        got = env.rows(text)
        want = expected_rows(case)
        a.check(
            got == want,
            f"select caso {i} {where!r}/{order!r}/{limit}/{offset}",
            (got[:3], want[:3]),
        )
        a.check(len(got) == len(want), f"select caso {i} cuenta", (len(got), len(want)))
    # recorrido por páginas: unión exacta, sin repetidos, en orden
    seen: list[int] = []
    for page in range(5):
        text = s.select_table_sql(ROWS, order_by="id", limit=7, offset=page * 7)
        seen += [r[0] for r in env.rows(text)]
    a.check(seen == list(range(1, N_ROWS + 1)), "recorrido por páginas", seen)
    # nombres hostiles: tabla con espacios, comillas, backticks y unicode
    hc = q(engine, HOSTILE_COL)
    hostile = [
        ("", "id", 100, 0, hostile_values()),
        (f"{hc} = 'h-3'", "id", 10, 0, [(3, "h-3")]),
        ("", f"{hc} DESC", 3, 1, [(6, "h-6"), (5, "h-5"), (4, "h-4")]),
        (f"{hc} LIKE 'h-%' AND id > 4", "id DESC", 10, 0, [(7, "h-7"), (6, "h-6"), (5, "h-5")]),
    ]
    for j, (where, order, limit, offset, want) in enumerate(hostile):
        text = s.select_table_sql(
            HOSTILE_ROWS, where=where, order_by=order, limit=limit, offset=offset
        )
        got = env.rows(text)
        a.check(got == want, f"select hostil {j}", (text, got, want))
    # conteos exactos contra lo sembrado y contra COUNT(*) directo
    counts = {
        PARENT: 2,
        AUTO: len(AUTO_ROWS),
        COMP: 0,
        ROWS: N_ROWS,
        HOSTILE_ROWS: HOSTILE_N,
        HOSTILE_COMP: 0,
        VIEW: 2,
    }
    for table, want in counts.items():
        text = s.count_rows_sql(table)
        got = env.rows(text)
        direct = env.rows(f"SELECT COUNT(*) FROM {q(engine, table)}")
        a.check(got == [(want,)], f"count {table}", (text, got, want))
        a.check(got == direct, f"count {table} = COUNT(*) directo", (got, direct))
    # la columna generada llega calculada por el servidor
    gen = env.rows(s.select_table_sql(AUTO, order_by="id"))
    names = [r[1] for r in gen]
    lens = [r[2] for r in gen]
    a.check(
        names == [n for _, n in AUTO_ROWS] and lens == [len(n) for _, n in AUTO_ROWS],
        "columna generada en el select",
        gen,
    )
    return a


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(240)
def test_table_meta_select_and_count(engine: str, env: Env, record: Any) -> None:
    a = scenario_select(env)
    record.check(f"table_meta_select_{engine}", a.metrics(), hard(40))


HOSTILE_WHERE = [
    "1=1; DROP TABLE t73_rows",
    "1=1 /* sin cerrar",
    "label = 'sin cerrar",
    "0=1 OR 1=1; DELETE FROM t73_rows",
    "1=1\n;\nDELETE FROM t73_rows",
    "'; DROP TABLE t73_rows; --",
    "id = 1;",
    "label = 'a\\'b'",
    "1=1) ; DROP TABLE t73_rows; (",
]
HOSTILE_ORDER = [
    "id; DROP TABLE t73_rows",
    "id /* sin cerrar",
    "id LIMIT 1; DELETE FROM t73_rows",
    "id\n;\nTRUNCATE t73_rows",
]


def scenario_hostile_clauses(env: Env) -> Audit:
    a = Audit()
    s = env.s
    for where in HOSTILE_WHERE:
        try:
            text = s.select_table_sql(ROWS, where=where)
        except ValueError:
            a.check(True, "where rechazado")
        else:
            a.check(False, f"where hostil aceptado {where!r}", text)
    for order in HOSTILE_ORDER:
        try:
            text = s.select_table_sql(ROWS, order_by=order)
        except ValueError:
            a.check(True, "order_by rechazado")
        else:
            a.check(False, f"order_by hostil aceptado {order!r}", text)
    for kwargs in (
        {"limit": 0},
        {"limit": 100_001},
        {"limit": True},
        {"offset": -1},
        {"limit": "5"},
    ):
        with pytest.raises(ValueError):
            s.select_table_sql(ROWS, **kwargs)
        a.check(True, f"límite inválido {kwargs}")
    for bad in ("", "a\x00b", "x" * 129):
        with pytest.raises(ValueError):
            s.select_table_sql(bad)
        a.check(True, f"nombre inválido {bad[:8]!r}")
    a.check(env.rows(f"SELECT COUNT(*) FROM {ROWS}") == [(N_ROWS,)], "t73_rows intacta", "filas")
    a.check(s.state.value == "ready", "sesión READY", s.state)
    return a


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(240)
def test_table_meta_hostile_clauses_rejected(engine: str, env: Env, record: Any) -> None:
    a = scenario_hostile_clauses(env)
    record.check(f"table_meta_hostile_{engine}", a.metrics(), hard(20))


# ----------------------------------------- esquemas, vistas, sin tope y vaciar/eliminar

SCH = "t73_ms"
SCH_HOSTILE = 't73_ s"q`x'
T_IN = "t73_in"
V_IN = "t73_inv"
V_TWO = "t73_v2"
V_HOSTILE = 't73_ v`q"x ñ'
MV = "t73_mv"
DZ = "t73_dz"
DZV = "t73_dzv"
DZ_HOSTILE = "t73_ dz`q\"x ñ日 'k'"
DB_NAME = "tdb_eval"
SYSTEM_SCHEMAS = ("information_schema", "pg_catalog", "pg_toast")


def mine(names: Any) -> list[str]:
    return sorted(str(n) for n in names if str(n).startswith("t73_"))


def scenario_schemas_and_views(env: Env) -> Audit:
    """`list_schemas`, `list_views` y `list_tables` contra el catálogo del servidor."""
    a = Audit()
    s, engine = env.s, env.engine
    pg = engine == "postgresql"
    created: list[str] = []
    try:
        if pg:
            stmts = [
                f"CREATE SCHEMA IF NOT EXISTS {SCH}",
                f"CREATE SCHEMA IF NOT EXISTS {q(engine, SCH_HOSTILE)}",
                f"CREATE TABLE {SCH}.{T_IN} (id integer PRIMARY KEY)",
                f"CREATE VIEW {SCH}.{V_IN} AS SELECT id FROM {SCH}.{T_IN}",
                f"CREATE TABLE {q(engine, SCH_HOSTILE)}.{T_IN} (id integer PRIMARY KEY)",
                f"CREATE MATERIALIZED VIEW {MV} AS SELECT id FROM {ROWS}",
            ]
            created = [
                f"DROP MATERIALIZED VIEW IF EXISTS {MV}",
                f"DROP SCHEMA IF EXISTS {SCH} CASCADE",
                f"DROP SCHEMA IF EXISTS {q(engine, SCH_HOSTILE)} CASCADE",
            ]
        else:
            stmts = [f"CREATE VIEW {q(engine, V_HOSTILE)} AS SELECT id FROM {ROWS}"]
            created = [f"DROP VIEW IF EXISTS {q(engine, V_HOSTILE)}"]
        stmts += [f"CREATE VIEW {V_TWO} AS SELECT id, code FROM {VIEW}"]
        created.insert(0, f"DROP VIEW IF EXISTS {V_TWO}")
        exec_all(s, stmts)

        if pg:
            want = sorted(
                str(r[0])
                for r in env.rows(
                    "SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%' "
                    "AND nspname <> 'information_schema' AND has_schema_privilege(nspname, 'USAGE')"
                )
            )
            got = s.list_schemas()
            a.check(sorted(got) == want, "list_schemas = pg_namespace", (got, want))
            a.check(got == sorted(got), "list_schemas en orden alfabético", got)
            for name in ("public", SCH, SCH_HOSTILE):
                a.check(name in got, f"list_schemas incluye {name!r}", got)
            for name in SYSTEM_SCHEMAS:
                a.check(name not in got, f"list_schemas oculta {name}", got)
            a.check(not any(n.startswith("pg_") for n in got), "list_schemas sin pg_*", got)
            a.check(s.list_schemas(DB_NAME) == got, "list_schemas con la base activa", "")
            with pytest.raises(DatabaseError):
                s.list_schemas("otra_base_que_no_existe")
            a.check(True, "list_schemas de otra base lanza DatabaseError")
            # tablas y vistas del esquema propio y del hostil, sin mezclar con public
            a.check(s.list_tables(SCH) == [T_IN], "list_tables(esquema)", s.list_tables(SCH))
            a.check(s.list_views(SCH) == [V_IN], "list_views(esquema)", s.list_views(SCH))
            a.check(
                s.list_tables(SCH_HOSTILE) == [T_IN] and s.list_views(SCH_HOSTILE) == [],
                "esquema hostil",
                (s.list_tables(SCH_HOSTILE), s.list_views(SCH_HOSTILE)),
            )
            a.check(
                env.rows(s.select_table_sql(T_IN, SCH_HOSTILE, limit=None)) == [],
                "select de tabla en esquema hostil",
                s.select_table_sql(T_IN, SCH_HOSTILE, limit=None),
            )
            a.check(
                T_IN not in s.list_tables(), "las tablas de otro esquema no salen en public", ""
            )
            mv_views = s.list_views()
            a.check(MV in mv_views, "la vista materializada sale en list_views", mv_views)
            a.check(MV not in s.list_tables(), "la vista materializada no sale en list_tables", "")
            server_views = mine(
                r[0]
                for r in env.rows(
                    "SELECT viewname FROM pg_views WHERE schemaname = current_schema() "
                    "UNION ALL SELECT matviewname FROM pg_matviews "
                    "WHERE schemaname = current_schema()"
                )
            )
            a.check(mine(mv_views) == server_views, "list_views = pg_views + pg_matviews", mv_views)
        else:
            a.check(s.list_schemas() == [], "list_schemas es [] en MySQL/MariaDB", s.list_schemas())
            server_views = mine(
                r[0]
                for r in env.rows(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = DATABASE() AND table_type = 'VIEW'"
                )
            )
            a.check(
                mine(s.list_views()) == server_views,
                "list_views = information_schema",
                (s.list_views(), server_views),
            )
            a.check(V_HOSTILE in s.list_views(), "vista de nombre hostil", s.list_views())
            a.check(
                env.rows(f"SELECT COUNT(*) FROM {q(engine, V_HOSTILE)}") == [(N_ROWS,)],
                "vista hostil consultable",
                "",
            )
        a.check(
            V_TWO in s.list_views() and VIEW in s.list_views(), "vistas sembradas", s.list_views()
        )
        views_now = set(s.list_views())
        tables_now = set(s.list_tables())
        a.check(
            not views_now & tables_now,
            "list_tables y list_views no comparten nombres",
            views_now & tables_now,
        )
        a.check(
            sorted(mine(tables_now)) == sorted(seeded_tables(engine)),
            "list_tables solo trae tablas base",
            mine(tables_now),
        )
    finally:
        for stmt in created:
            run_text(s, stmt)
    return a


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(240)
def test_table_meta_schemas_and_views(engine: str, env: Env, record: Any) -> None:
    a = scenario_schemas_and_views(env)
    record.check(f"table_meta_schemas_views_{engine}", a.metrics(), hard(5))


def scenario_select_unbounded(env: Env) -> Audit:
    """`select_table_sql(limit=None)`: texto exacto, sin LIMIT, y devuelve TODAS las filas."""
    a = Audit()
    s, engine = env.s, env.engine
    t = q(engine, ROWS)
    a.check(
        s.select_table_sql(ROWS, limit=None) == f"SELECT *\nFROM {t}",
        "texto sin tope",
        s.select_table_sql(ROWS, limit=None),
    )
    a.check(
        s.select_table_sql(ROWS, limit=None, where="grp = 2", order_by="id DESC")
        == f"SELECT *\nFROM {t}\nWHERE grp = 2\nORDER BY id DESC",
        "texto sin tope con where y order",
        "",
    )
    schema = "public" if engine == "postgresql" else "tdb_eval"
    a.check(
        s.select_table_sql(ROWS, schema, limit=None) == f"SELECT *\nFROM {q(engine, schema)}.{t}",
        "texto sin tope calificado",
        s.select_table_sql(ROWS, schema, limit=None),
    )
    a.check(
        s.select_table_sql(ROWS, limit=200) == f"SELECT *\nFROM {t}\nLIMIT 200",
        "el límite por defecto sigue siendo 200",
        s.select_table_sql(ROWS),
    )
    a.check("LIMIT" not in s.select_table_sql(ROWS, limit=None).upper(), "sin LIMIT", "")
    a.check(
        env.rows(s.select_table_sql(ROWS, limit=None, order_by="id")) == row_values(),
        "todas las filas exactas",
        "",
    )
    a.check(
        [
            r[0]
            for r in env.rows(
                s.select_table_sql(ROWS, limit=None, where="grp = 2", order_by="id DESC")
            )
        ]
        == sorted((i for i, g, _ in row_values() if g == 2), reverse=True),
        "filtro y orden sin tope",
        "",
    )
    a.rejects(lambda: s.select_table_sql(ROWS, limit=None, offset=5), "limit=None con offset")
    for where in HOSTILE_WHERE[:4]:
        a.rejects(
            lambda where=where: s.select_table_sql(ROWS, limit=None, where=where),
            f"where hostil sin tope {where[:16]!r}",
        )
    # tabla grande: 120 000 filas completas, conteo exacto del servidor y por el cursor
    exec_all(s, bulk_statements(engine))
    try:
        text = s.select_table_sql(BULK, limit=None)
        a.check(env.rows(s.count_rows_sql(BULK)) == [(BULK_N,)], "bulk sembrada", "")
        mark = len(s.t_events)
        done = run_text(s, text, timeout=180)
        a.check(done.status is RunStatus.COMPLETED, "bulk sin tope completó", done)
        cursor = next(
            e.result
            for e in reversed(s.t_events[mark:])
            if isinstance(e, StatementFinished) and e.result is not None
        )
        total, last = 0, 0
        while True:
            page = cursor.fetch(10_000)
            total += len(page.rows)
            last = max([last, *(int(r[0]) for r in page.rows)])
            if not page.has_more:
                break
        a.check(
            total == BULK_N and last == BULK_N,
            "cursor sin tope devuelve las 120000 filas",
            (total, last),
        )
    finally:
        run_text(s, f"DROP TABLE IF EXISTS {q(engine, BULK)}")
    return a


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(300)
def test_table_meta_select_unbounded(engine: str, env: Env, record: Any) -> None:
    a = scenario_select_unbounded(env)
    record.check(f"table_meta_unbounded_{engine}", a.metrics(), hard(15))


def plan_of(session: Any, text: str) -> Any:
    return session.plan(text, Scope.ALL)


def scenario_danger(env: Env) -> Audit:
    """TRUNCATE/DROP generados por `session` ejecutados con plan + run: efecto y riesgo del guard."""
    a = Audit()
    s, engine = env.s, env.engine
    pg = engine == "postgresql"
    scopes = [None, "public" if pg else "tdb_eval"]
    exact = lambda verb, name, scope: (  # noqa: E731
        f"{verb} {q(engine, scope)}.{q(engine, name)}" if scope else f"{verb} {q(engine, name)}"
    )
    for scope in scopes:
        tag = scope or "sin calificar"
        exec_all(
            s,
            [
                f"DROP TABLE IF EXISTS {DZ}",
                f"CREATE TABLE {DZ} (id INT NOT NULL, PRIMARY KEY (id))",
                f"INSERT INTO {DZ} (id) VALUES (1), (2), (3), (4), (5)",
                f"CREATE VIEW {DZV} AS SELECT id FROM {DZ}",
            ],
        )
        # vaciar
        text = s.truncate_table_sql(DZ, scope)
        a.check(text == exact("TRUNCATE TABLE", DZ, scope), f"texto de vaciar ({tag})", text)
        plan = plan_of(s, text)
        a.check(
            len(plan.statements) == 1 and Risk.TRUNCATE in plan.statements[0].risks,
            f"vaciar se clasifica truncate ({tag})",
            plan.statements,
        )
        a.check(
            plan.action is Action.CONFIRM,
            f"vaciar tiene el piso de confirmación aun con política abierta ({tag})",
            plan.action,
        )
        done = run_text(s, text)
        a.check(done.status is RunStatus.COMPLETED, f"vaciar completó ({tag})", done)
        a.check(
            env.rows(f"SELECT COUNT(*) FROM {DZ}") == [(0,)], f"vaciar dejó 0 filas ({tag})", ""
        )
        a.check(DZ in s.list_tables(), f"vaciar conserva la tabla ({tag})", s.list_tables())
        a.check(
            len(env.rows(f"SELECT * FROM {DZV}")) == 0 and DZV in s.list_views(),
            f"la vista sobre la tabla vaciada sigue ahí ({tag})",
            "",
        )
        # eliminar la vista
        text = s.drop_view_sql(DZV, scope)
        a.check(text == exact("DROP VIEW", DZV, scope), f"texto de eliminar vista ({tag})", text)
        plan = plan_of(s, text)
        a.check(
            Risk.DROP in plan.statements[0].risks,
            f"eliminar vista es drop ({tag})",
            plan.statements,
        )
        run_text(s, text)
        a.check(DZV not in s.list_views(), f"la vista se eliminó ({tag})", s.list_views())
        a.check(DZ in s.list_tables(), f"eliminar la vista conserva la tabla ({tag})", "")
        # eliminar la tabla
        text = s.drop_table_sql(DZ, scope)
        a.check(text == exact("DROP TABLE", DZ, scope), f"texto de eliminar tabla ({tag})", text)
        plan = plan_of(s, text)
        a.check(
            Risk.DROP in plan.statements[0].risks,
            f"eliminar tabla es drop ({tag})",
            plan.statements,
        )
        run_text(s, text)
        a.check(DZ not in s.list_tables(), f"la tabla se eliminó ({tag})", s.list_tables())
    # nombre hostil: el citado sobrevive al viaje completo
    hostile = q(engine, DZ_HOSTILE)
    exec_all(
        s,
        [
            f"CREATE TABLE {hostile} (id INT NOT NULL, PRIMARY KEY (id))",
            f"INSERT INTO {hostile} (id) VALUES (1)",
        ],
    )
    text = s.truncate_table_sql(DZ_HOSTILE)
    plan = plan_of(s, text)
    a.check(
        len(plan.statements) == 1 and Risk.TRUNCATE in plan.statements[0].risks,
        "vaciar con nombre hostil se clasifica truncate",
        plan.statements,
    )
    run_text(s, text)
    a.check(env.rows(f"SELECT COUNT(*) FROM {hostile}") == [(0,)], "vaciar hostil dejó 0 filas", "")
    run_text(s, s.drop_table_sql(DZ_HOSTILE))
    a.check(DZ_HOSTILE not in s.list_tables(), "eliminar hostil", s.list_tables())
    # producción: la política bloquea y la tabla queda intacta
    exec_all(
        s,
        [
            f"CREATE TABLE {DZ} (id INT NOT NULL, PRIMARY KEY (id))",
            f"INSERT INTO {DZ} (id) VALUES (1), (2)",
            f"CREATE VIEW {DZV} AS SELECT id FROM {DZ}",
        ],
    )
    prod = open_prod_session(env)
    try:
        for label, text in (
            ("vaciar", prod.truncate_table_sql(DZ)),
            ("eliminar tabla", prod.drop_table_sql(DZ)),
            ("eliminar vista", prod.drop_view_sql(DZV)),
        ):
            plan = prod.plan(text, Scope.ALL)
            a.check(plan.blocked, f"producción bloquea {label}", plan.action)
            done = prod.run(plan, None).wait(60) if not plan.blocked else None
            a.check(done is None, f"producción no ejecuta {label}", done)
        a.check(
            env.rows(f"SELECT COUNT(*) FROM {DZ}") == [(2,)], "producción dejó la tabla intacta", ""
        )
        a.check(DZV in s.list_views(), "producción dejó la vista intacta", "")
    finally:
        run_text(s, f"DROP VIEW IF EXISTS {DZV}")
        run_text(s, f"DROP TABLE IF EXISTS {DZ}")
    return a


def open_prod_session(env: Env) -> Any:
    return env.open_extra(PROD_ENV, PROD_POLICY)


@pytest.mark.parametrize("engine", SQL_ENGINES)
@pytest.mark.timeout(300)
def test_table_meta_truncate_drop_via_plan_run(engine: str, env: Env, record: Any) -> None:
    a = scenario_danger(env)
    record.check(f"table_meta_danger_{engine}", a.metrics(), hard(35))


# ----------------------------------------------------------------- table_ddl


def snapshot_all(env: Env, database: str | None = None) -> dict[str, Any]:
    return {n: norm_info(env.s.table_info(n, database)) for n in [*seeded_tables(env.engine), VIEW]}


def scenario_ddl_mysql(env: Env) -> Audit:
    a = Audit()
    s, engine = env.s, env.engine
    names = [*seeded_tables(engine), VIEW]
    before = snapshot_all(env)
    truths = {n: truth(engine, env.rows, n) for n in names}
    ddls = {n: s.table_ddl(n) for n in names}
    for n, ddl in ddls.items():
        a.check(ddl.upper().startswith("CREATE "), f"{n} DDL empieza con CREATE", ddl[:40])
    drop_order = [VIEW, HOSTILE_ROWS, HOSTILE_COMP, ROWS, AUTO, COMP, PARENT]
    for n in drop_order:
        done = run_text(s, f"DROP {'VIEW' if n == VIEW else 'TABLE'} {q(engine, n)}")
        a.check(done.status is RunStatus.COMPLETED, f"drop {n}", done)
    create_order = [PARENT, AUTO, COMP, ROWS, HOSTILE_ROWS, HOSTILE_COMP, VIEW]
    for n in create_order:
        done = run_text(s, ddls[n])
        a.check(
            done.status is RunStatus.COMPLETED,
            f"DDL ejecutable {n}",
            getattr(done, "message", done),
        )
    after = snapshot_all(env)
    for n in names:
        a.check(
            after[n] == before[n], f"{n} idéntica tras recrear con su DDL", (before[n], after[n])
        )
        a.check(truth(engine, env.rows, n) == truths[n], f"{n} verdad del servidor igual", n)
    return a


def scenario_ddl_pg(env: Env) -> tuple[Audit, dict[str, bool]]:
    a = Audit()
    s = env.s
    names = [*seeded_tables("postgresql"), VIEW]
    base = str(env.rows("SELECT current_schema()")[0][0])
    run_text(s, f"DROP SCHEMA IF EXISTS {COPY_SCHEMA} CASCADE")
    run_text(s, f"CREATE SCHEMA {COPY_SCHEMA}")
    limits: dict[str, bool] = {}
    try:
        original = snapshot_all(env)
        truths = {n: truth("postgresql", env.rows, n) for n in names}
        order = [PARENT, AUTO, COMP, ROWS, HOSTILE_ROWS, HOSTILE_COMP, VIEW]
        for n in order:
            ddl = s.table_ddl(n)
            a.check(f'"{base}".' in ddl, f"{n} DDL calificado con su esquema", ddl[:60])
            ddl_copy = ddl.replace(f'"{base}".', f'"{COPY_SCHEMA}".')
            done = run_text(s, ddl_copy)
            a.check(
                done.status is RunStatus.COMPLETED,
                f"DDL ejecutable en esquema temporal {n}",
                getattr(done, "message", done),
            )
        copy = snapshot_all(env, COPY_SCHEMA)
        for n in names:
            same_cols = original[n][1] == copy[n][1]
            a.check(
                same_cols,
                f"{n} columnas, tipos, nulabilidad, default y extra",
                (original[n][1], copy[n][1]),
            )
            a.check(original[n][2] == copy[n][2], f"{n} PK", (original[n][2], copy[n][2]))
            uniq_o = sorted(i for i in original[n][3] if i[2])
            uniq_c = sorted(i for i in copy[n][3] if i[2])
            a.check(uniq_o == uniq_c, f"{n} índices únicos", (uniq_o, uniq_c))
            a.check(
                original[n][3] == copy[n][3], f"{n} todos los índices", (original[n][3], copy[n][3])
            )
            a.check(
                original[n][4] == copy[n][4], f"{n} claves foráneas", (original[n][4], copy[n][4])
            )
            a.check(
                original[n][0] == copy[n][0], f"{n} tipo de objeto", (original[n][0], copy[n][0])
            )
        run_text(s, f"SET search_path TO {COPY_SCHEMA}")
        try:
            for n in names:
                got = truth("postgresql", env.rows, n)
                a.check(
                    got == truths[n],
                    f"{n} verdad del servidor de la copia = original",
                    (got, truths[n]),
                )
        finally:
            run_text(s, "SET search_path TO DEFAULT")
        limits = pg_known_limits(env, a, base)
    finally:
        run_text(s, f"DROP SCHEMA IF EXISTS {COPY_SCHEMA} CASCADE")
        run_text(s, "DROP TABLE IF EXISTS t73_lim")
    return a, limits


def pg_known_limits(env: Env, a: Audit, base: str) -> dict[str, bool]:
    """Lo que el README del driver dice que el DDL de PostgreSQL pierde, medido en el servidor."""
    s = env.s
    run_text(s, "DROP TABLE IF EXISTS t73_lim")
    exec_all(
        s,
        [
            "CREATE TABLE t73_lim (id integer PRIMARY KEY, n integer NOT NULL CHECK (n > 0), "
            "tag text, CONSTRAINT my_pk_name_unused UNIQUE (tag))",
            "CREATE UNIQUE INDEX t73_lim_partial ON t73_lim (n) WHERE n > 5",
            "CREATE INDEX t73_lim_hash ON t73_lim USING hash (tag)",
            "COMMENT ON TABLE t73_lim IS 'comentario'",
        ],
    )
    ddl = s.table_ddl("t73_lim").replace(f'"{base}".', f'"{COPY_SCHEMA}".')
    done = run_text(s, ddl)
    a.check(done.status is RunStatus.COMPLETED, "DDL con límites conocidos se ejecuta", done)
    q_ = lambda sch, extra: env.rows(  # noqa: E731
        "SELECT count(*) FROM pg_constraint co JOIN pg_class c ON c.oid = co.conrelid "
        f"JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = '{sch}' "
        f"AND c.relname = 't73_lim' AND {extra}"
    )[0][0]
    pred = lambda sch: env.rows(  # noqa: E731
        "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid "
        f"JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = '{sch}' "
        "AND c.relname = 't73_lim' AND i.indpred IS NOT NULL"
    )[0][0]
    methods = lambda sch: sorted(  # noqa: E731
        str(r[0])
        for r in env.rows(
            "SELECT am.amname FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid "
            "JOIN pg_class ic ON ic.oid = i.indexrelid JOIN pg_am am ON am.oid = ic.relam "
            f"JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = '{sch}' "
            "AND c.relname = 't73_lim'"
        )
    )
    comment = lambda sch: env.rows(  # noqa: E731
        "SELECT obj_description(c.oid, 'pg_class') FROM pg_class c JOIN pg_namespace n "
        f"ON n.oid = c.relnamespace WHERE n.nspname = '{sch}' AND c.relname = 't73_lim'"
    )[0][0]
    return {
        "check_lost": q_(base, "co.contype = 'c'") == 1
        and q_(COPY_SCHEMA, "co.contype = 'c'") == 0,
        "partial_where_lost": pred(base) == 1 and pred(COPY_SCHEMA) == 0,
        "index_method_lost": "hash" in methods(base) and "hash" not in methods(COPY_SCHEMA),
        "comment_lost": comment(base) == "comentario" and comment(COPY_SCHEMA) is None,
    }


@pytest.mark.parametrize("engine", ["mysql", "mariadb"])
@pytest.mark.timeout(240)
def test_table_meta_ddl_executable_roundtrip(engine: str, env: Env, record: Any) -> None:
    a = scenario_ddl_mysql(env)
    record.check(f"table_meta_ddl_{engine}", a.metrics(), hard(30))


@pytest.mark.parametrize("engine", ["postgresql"])
@pytest.mark.timeout(240)
def test_table_meta_ddl_copy_in_temp_schema(engine: str, env: Env, record: Any) -> None:
    a, limits = scenario_ddl_pg(env)
    metrics = a.metrics()
    metrics.update({f"known_limit_{k}": int(v) for k, v in limits.items()})
    thresholds = hard(60)
    # Los límites documentados se miden y se reportan; si el driver los corrige, no es un fallo.
    thresholds["known_limit_check_lost"] = (">=", 0)
    record.check(f"table_meta_ddl_{engine}", metrics, thresholds)
    print(f"[limites conocidos PostgreSQL] {limits}")


# ------------------------------------------------------------------ MongoDB


COLL = "t73_c"
HOSTILE_COLL = 't73_ sp"q`x ñ日'
VIEW_C = "t73_view"


@pytest.fixture
def mongo_env(mongo_client: Any, mongo_port: int) -> Any:
    name = f"t73_mdb_{uuid.uuid4().hex[:8]}"
    db = mongo_client[name]
    db[COLL].insert_many(
        [
            {"_id": i, "g": i % 3, "s": f"x{i:02d}", "o": {"k": i}, "m": i if i % 2 else f"t{i}"}
            for i in range(1, 21)
        ]
    )
    db[COLL].create_index([("s", 1)], unique=True, name="s_u")
    db[COLL].create_index([("g", 1), ("o.k", -1)], name="g_ok")
    db[HOSTILE_COLL].insert_many([{"_id": i, "v": i, "w": f"v{i}"} for i in range(7)])
    db.create_collection(VIEW_C, viewOn=COLL, pipeline=[{"$match": {"g": 1}}])
    events: list[Any] = []
    conn = direct_conn(mongo_port, name, "tdb/t73-mongo")
    session = open_mongo_session(conn, LOCAL_ENV, OPEN, on_event=events.append)
    session.t_events = events
    yield dataclasses.make_dataclass("MongoEnv", ["name", "db", "s", "port"])(
        name, db, session, mongo_port
    )
    session.close()
    mongo_client.drop_database(name)


def mongo_docs(session: Any, text: str) -> tuple[list[str], list[tuple]]:
    mark = len(session.t_events)
    done = run_text(session, text)
    assert done.status is RunStatus.COMPLETED, (text, done)
    for event in reversed(session.t_events[mark:]):
        if isinstance(event, StatementFinished) and event.result is not None:
            res = event.result
            return [c.name for c in res.columns], [tuple(r) for r in res.fetch(100_000).rows]
    return [], []


def index_truth(db: Any, coll: str) -> list[tuple[str, tuple[str, ...], bool]]:
    if coll == VIEW_C:
        return []
    return sorted(
        (ix["name"], tuple(ix["key"].keys()), bool(ix.get("unique", False)))
        for ix in db[coll].list_indexes()
        if ix["name"] != "_id_"
    )


def scenario_mongo(m: Any) -> tuple[Audit, dict[str, float]]:
    a = Audit()
    s, db = m.s, m.db
    colls = sorted(
        c["name"]
        for c in db.list_collections()
        if c["type"] == "collection" and not c["name"].startswith("system.")
    )
    views = sorted(c["name"] for c in db.list_collections() if c["type"] == "view")
    a.check(sorted(s.list_tables()) == colls, "list_tables", (s.list_tables(), colls))
    a.check(sorted(s.list_views()) == views == [VIEW_C], "list_views", (s.list_views(), views))
    for name in [COLL, HOSTILE_COLL, VIEW_C]:
        info = s.table_info(name)
        is_view = name == VIEW_C
        a.check(info.kind == ("view" if is_view else "collection"), f"{name} kind", info.kind)
        docs = list(db[name].find())
        fields = {k for d in docs for k in d}
        a.check(
            {c.name for c in info.columns} == fields,
            f"{name} campos",
            ([c.name for c in info.columns], fields),
        )
        a.check(tuple(info.primary_key) == ("_id",), f"{name} _id", info.primary_key)
        mine = sorted((i.name, tuple(i.columns), i.unique) for i in info.indexes)
        a.check(mine == index_truth(db, name), f"{name} índices", (mine, index_truth(db, name)))
        ddl = json.loads(s.table_ddl(name))
        a.check(
            ddl["database"] == m.name and ddl["collection"] == name,
            f"{name} DDL ubica",
            ddl["collection"],
        )
        a.check(
            ddl["type"] == ("view" if is_view else "collection"), f"{name} DDL tipo", ddl["type"]
        )
        ddl_ix = sorted(
            (ix["name"], tuple(ix["key"].keys()), bool(ix.get("unique", False)))
            for ix in ddl["indexes"]
            if ix["name"] != "_id_"
        )
        a.check(
            ddl_ix == index_truth(db, name), f"{name} DDL índices", (ddl_ix, index_truth(db, name))
        )
    types = {c.name: c.type_name for c in s.table_info(COLL).columns}
    a.check(
        types["_id"] == "int"
        and types["s"] == "string"
        and types["o"] == "object"
        and types["g"] == "int",
        "tipos de campo",
        types,
    )
    a.check("m" in types, "campo de tipos mixtos presente", types)
    view_doc = json.loads(s.table_ddl(VIEW_C))
    a.check(
        view_doc["options"]["viewOn"] == COLL
        and view_doc["options"]["pipeline"] == [{"$match": {"g": 1}}],
        "DDL de la vista",
        view_doc["options"],
    )
    # el DDL es suficiente para recrear la colección con sus índices en otra base
    twin = f"{m.name}_twin"
    ddl = json.loads(s.table_ddl(COLL))
    m.db.client[twin].create_collection(COLL, **ddl["options"])
    for ix in ddl["indexes"]:
        if ix["name"] != "_id_":
            keys = list(ix["key"].items())
            extra = {k: v for k, v in ix.items() if k not in ("v", "key", "name")}
            m.db.client[twin][COLL].create_index(keys, name=ix["name"], **extra)
    a.check(
        index_truth(m.db.client[twin], COLL) == index_truth(db, COLL),
        "DDL recrea los índices",
        twin,
    )
    m.db.client.drop_database(twin)
    # find exacto: filtro, orden, límite y desplazamiento
    cases = [
        ("", "{_id: 1}", 5, 0, lambda i: True, lambda i: i),
        ("{g: 1}", "{_id: -1}", 2, 1, lambda i: i % 3 == 1, lambda i: -i),
        ("{_id: {$gte: 5, $lte: 12}}", "{s: -1}", 4, 2, lambda i: 5 <= i <= 12, lambda i: -i),
        (
            "{g: {$in: [0, 2]}, 'o.k': {$gt: 10}}",
            "{g: 1, _id: -1}",
            100,
            0,
            lambda i: i % 3 in (0, 2) and i > 10,
            lambda i: (i % 3, -i),
        ),
        ("", "{_id: 1}", 5, 20, lambda i: True, lambda i: i),
        ("{_id: -1}", "{_id: 1}", 5, 0, lambda i: False, lambda i: i),
    ]
    for n, (where, order, limit, offset, pred, key) in enumerate(cases):
        text = s.select_table_sql(COLL, where=where, order_by=order, limit=limit, offset=offset)
        cols, rows = mongo_docs(s, text)
        want = [i for i in sorted((i for i in range(1, 21) if pred(i)), key=key)][
            offset : offset + limit
        ]
        got = [r[cols.index("_id")] for r in rows] if rows else []
        a.check(got == want, f"find caso {n} {where!r}", (got, want, text))
    seen: list[int] = []
    for page in range(4):
        _, rows = mongo_docs(
            s, s.select_table_sql(COLL, order_by="{_id: 1}", limit=6, offset=page * 6)
        )
        seen += [r[0] for r in rows]
    a.check(seen == list(range(1, 21)), "recorrido por páginas", seen)
    _, rows = mongo_docs(
        s, s.select_table_sql(HOSTILE_COLL, order_by="{_id: -1}", limit=3, offset=1)
    )
    a.check([r[0] for r in rows] == [5, 4, 3], "find de colección hostil", rows)
    for name, want in ((COLL, 20), (HOSTILE_COLL, 7), (VIEW_C, 7)):
        _, rows = mongo_docs(s, s.count_rows_sql(name))
        a.check(rows == [(want,)], f"count {name}", rows)
    for where in ("{}).hint({_id: 1", "{}); db.t73_c.drop(", "{g: 1"):
        try:
            s.select_table_sql(COLL, where=where)
        except ValueError:
            a.check(True, "where hostil rechazado")
        else:
            a.check(False, f"where hostil aceptado {where!r}")
    # un `.limit` o `.skip` extra se acepta, pero el último, el pedido, es el que manda
    _, rows = mongo_docs(
        s, s.select_table_sql(COLL, where="{g: 1}).limit(1000000", limit=3, order_by="{_id: 1}")
    )
    a.check([r[0] for r in rows] == [1, 4, 7], "limit extra no ensancha la lectura", rows)
    _, rows = mongo_docs(s, s.select_table_sql(COLL, order_by="{_id: 1}).skip(5", limit=2))
    a.check([r[0] for r in rows] == [1, 2], "skip extra no desplaza la lectura", rows)
    for order in ("{_id: 1}); db.t73_c.drop(", "{_id: 1"):
        try:
            s.select_table_sql(COLL, order_by=order)
        except ValueError:
            a.check(True, "order_by hostil rechazado")
        else:
            a.check(False, f"order_by hostil aceptado {order!r}")
    a.check(
        db[COLL].count_documents({}) == 20 and COLL in db.list_collection_names(),
        "colección intacta",
        db[COLL].count_documents({}),
    )
    return a, {}


@pytest.mark.parametrize("engine", ["mongodb"])
@pytest.mark.timeout(240)
def test_table_meta_mongo(engine: str, mongo_env: Any, record: Any) -> None:
    a, _ = scenario_mongo(mongo_env)
    record.check("table_meta_mongo", a.metrics(), hard(40))


# ------------------------------------------------- MongoDB: vistas y vaciar/eliminar

M_DZ = "t73_dz"
M_DZV = "t73_dzv"
M_HOSTILE_VIEW = 't73_ vw"q`x ñ'


def scenario_mongo_views_and_danger(m: Any) -> Audit:
    a = Audit()
    s, db = m.s, m.db
    db.create_collection(M_HOSTILE_VIEW, viewOn=COLL, pipeline=[{"$match": {"g": 2}}])
    colls = sorted(
        c["name"]
        for c in db.list_collections()
        if c["type"] == "collection" and not c["name"].startswith("system.")
    )
    views = sorted(c["name"] for c in db.list_collections() if c["type"] == "view")
    a.check(
        sorted(s.list_views()) == views,
        "list_views = list_collections(view)",
        (s.list_views(), views),
    )
    a.check(M_HOSTILE_VIEW in s.list_views(), "vista de nombre hostil", s.list_views())
    a.check(
        sorted(s.list_tables()) == colls,
        "list_tables = colecciones reales",
        (s.list_tables(), colls),
    )
    a.check(not set(s.list_tables()) & set(s.list_views()), "list_tables no mezcla vistas", "")
    a.check(s.list_schemas() == [], "list_schemas es [] en MongoDB", s.list_schemas())
    # sin tope: texto exacto y las 20 filas
    text = s.select_table_sql(COLL, limit=None)
    a.check(text == f'db.getCollection("{COLL}").find({{}}).skip(0)', "find sin tope exacto", text)
    cols, rows = mongo_docs(s, text)
    a.check(
        sorted(r[cols.index("_id")] for r in rows) == list(range(1, 21)),
        "find sin tope devuelve todo",
        len(rows),
    )
    with pytest.raises(ValueError):
        s.select_table_sql(COLL, limit=None, offset=3)
    a.check(True, "limit=None con offset se rechaza")
    # vaciar y eliminar con plan + run
    db[M_DZ].insert_many([{"_id": i} for i in range(5)])
    db.create_collection(M_DZV, viewOn=M_DZ, pipeline=[])
    text = s.truncate_table_sql(M_DZ)
    a.check(text == f'db.getCollection("{M_DZ}").deleteMany({{}})', "texto de vaciar", text)
    plan = s.plan(text, Scope.ALL)
    a.check(
        Risk.DELETE_WITHOUT_WHERE in plan.statements[0].risks,
        "vaciar es delete_without_where",
        plan.statements,
    )
    run_text(s, text)
    a.check(
        db[M_DZ].count_documents({}) == 0 and M_DZ in db.list_collection_names(),
        "vaciar dejó 0 documentos y la colección",
        "",
    )
    text = s.drop_view_sql(M_DZV)
    a.check(text == f'db.getCollection("{M_DZV}").drop()', "texto de eliminar vista", text)
    a.check(Risk.DROP in s.plan(text, Scope.ALL).statements[0].risks, "eliminar vista es drop", "")
    run_text(s, text)
    a.check(
        M_DZV not in s.list_views() and M_DZ in s.list_tables(),
        "la vista se eliminó y la colección queda",
        "",
    )
    text = s.drop_table_sql(M_DZ)
    a.check(text == f'db.getCollection("{M_DZ}").drop()', "texto de eliminar colección", text)
    run_text(s, text)
    a.check(M_DZ not in s.list_tables(), "la colección se eliminó", s.list_tables())
    # nombre hostil
    db[HOSTILE_COLL].insert_one({"_id": 99})
    run_text(s, s.truncate_table_sql(HOSTILE_COLL))
    a.check(db[HOSTILE_COLL].count_documents({}) == 0, "vaciar hostil", "")
    run_text(s, s.drop_view_sql(M_HOSTILE_VIEW))
    a.check(M_HOSTILE_VIEW not in s.list_views(), "eliminar vista hostil", s.list_views())
    run_text(s, s.drop_table_sql(HOSTILE_COLL))
    a.check(HOSTILE_COLL not in s.list_tables(), "eliminar colección hostil", s.list_tables())
    # producción: bloqueado
    conn = direct_conn(m.port, m.name, "tdb/t73-mongo-prod")
    prod = open_mongo_session(conn, PROD_ENV, PROD_POLICY)
    try:
        for label, text in (
            ("vaciar", prod.truncate_table_sql(COLL)),
            ("eliminar colección", prod.drop_table_sql(COLL)),
            ("eliminar vista", prod.drop_view_sql(VIEW_C)),
        ):
            a.check(prod.plan(text, Scope.ALL).blocked, f"producción bloquea {label}", text)
        a.check(
            db[COLL].count_documents({}) == 20 and VIEW_C in s.list_views(),
            "producción dejó todo intacto",
            "",
        )
    finally:
        prod.close()
    return a


@pytest.mark.parametrize("engine", ["mongodb"])
@pytest.mark.timeout(240)
def test_table_meta_mongo_views_and_danger(engine: str, mongo_env: Any, record: Any) -> None:
    a = scenario_mongo_views_and_danger(mongo_env)
    record.check("table_meta_mongo_danger", a.metrics(), hard(20))


# ---------------------------------------------------------------- sabotajes


@pytest.mark.parametrize("engine", ["postgresql"])
@pytest.mark.timeout(300)
def test_table_meta_detects_sabotage(engine: str, env: Env) -> None:
    """Cada sabotaje en proceso debe producir al menos una violación en el escenario que lo mide."""
    s = env.s
    results: dict[str, int] = {}

    def attempt(name: str, scenario: Callable[[Env], Audit], patch: Callable[[Any], Any]) -> None:
        restore = patch(s)
        try:
            results[name] = len(scenario(env).violations)
        except Exception as exc:  # noqa: BLE001 - un sabotaje destructivo rompe el escenario: detectado
            print(f"[sabotaje {name}] el escenario falló: {type(exc).__name__}")
            results[name] = 1
        finally:
            restore()
            env.cleanup()
            env.reseed()

    def patch_attr(name: str, wrapper: Callable[[Callable[..., Any]], Callable[..., Any]]):
        def apply(session: Any):
            original = getattr(type(session), name)
            setattr(type(session), name, wrapper(original))
            return lambda: setattr(type(session), name, original)

        return apply

    def no_pk(orig):
        def f(self, table, database=None):
            return dataclasses.replace(orig(self, table, database), primary_key=())

        return f

    def no_fk(orig):
        def f(self, table, database=None):
            return dataclasses.replace(orig(self, table, database), foreign_keys=())

        return f

    def all_nullable(orig):
        def f(self, table, database=None):
            info = orig(self, table, database)
            cols = tuple(dataclasses.replace(c, nullable=True) for c in info.columns)
            return dataclasses.replace(info, columns=cols)

        return f

    def ignore_offset(orig):
        def f(self, table, database=None, **kw):
            kw["offset"] = 0
            return orig(self, table, database, **kw)

        return f

    def ignore_order(orig):
        def f(self, table, database=None, **kw):
            kw["order_by"] = ""
            return orig(self, table, database, **kw)

        return f

    def count_off_by_one(orig):
        def f(self, table, database=None):
            return orig(self, table, database).replace("COUNT(*)", "COUNT(*) - 1")

        return f

    def accept_any_where(orig):
        def f(self, table, database=None, **kw):
            where = kw.get("where", "")
            if ";" in where or "/*" in where or "'" in where:
                return f"SELECT 1 /* {where.replace('*/', '')} */"
            return orig(self, table, database, **kw)

        return f

    def ddl_without_pk(orig):
        def f(self, table, database=None):
            return orig(self, table, database).replace("PRIMARY KEY", "UNIQUE")

        return f

    def bounded_anyway(orig):
        def f(self, table, database=None, **kw):
            if kw.get("limit", 200) is None:
                kw["limit"] = 200
            return orig(self, table, database, **kw)

        return f

    def tables_with_views(orig):
        def f(self, database=None):
            return sorted({*orig(self, database), *self.list_views(database)})

        return f

    def schemas_with_system(orig):
        def f(self, database=None):
            return sorted({*orig(self, database), "pg_catalog", "information_schema"})

        return f

    def truncate_is_drop(orig):
        def f(self, table, database=None):
            return orig(self, table, database).replace("TRUNCATE TABLE", "DROP TABLE")

        return f

    def drop_view_is_table(orig):
        def f(self, view, database=None):
            return orig(self, view, database).replace("DROP VIEW", "DROP TABLE")

        return f

    attempt(
        "select_sin_tope_con_limite",
        scenario_select_unbounded,
        patch_attr("select_table_sql", bounded_anyway),
    )
    attempt(
        "list_tables_mezcla_vistas",
        scenario_schemas_and_views,
        patch_attr("list_tables", tables_with_views),
    )
    attempt(
        "list_schemas_filtra_sistema",
        scenario_schemas_and_views,
        patch_attr("list_schemas", schemas_with_system),
    )
    attempt(
        "vaciar_es_eliminar", scenario_danger, patch_attr("truncate_table_sql", truncate_is_drop)
    )
    attempt(
        "eliminar_vista_es_tabla", scenario_danger, patch_attr("drop_view_sql", drop_view_is_table)
    )
    attempt("info_sin_pk", scenario_info, patch_attr("table_info", no_pk))
    attempt("info_sin_fk", scenario_info, patch_attr("table_info", no_fk))
    attempt("info_todo_nulable", scenario_info, patch_attr("table_info", all_nullable))
    attempt("select_ignora_offset", scenario_select, patch_attr("select_table_sql", ignore_offset))
    attempt("select_ignora_orden", scenario_select, patch_attr("select_table_sql", ignore_order))
    attempt("count_desfasado", scenario_select, patch_attr("count_rows_sql", count_off_by_one))
    attempt(
        "where_hostil_aceptado",
        scenario_hostile_clauses,
        patch_attr("select_table_sql", accept_any_where),
    )
    caught = {k: v for k, v in results.items() if v > 0}
    print(f"[sabotajes] {results}")
    assert len(caught) == len(results) >= 12, results
    # la copia por DDL también detecta un DDL que pierde la PK
    restore = patch_attr("table_ddl", ddl_without_pk)(s)
    try:
        a, _ = scenario_ddl_pg(env)
    finally:
        restore()
    assert a.violations, "un DDL sin PRIMARY KEY debe producir violaciones"
