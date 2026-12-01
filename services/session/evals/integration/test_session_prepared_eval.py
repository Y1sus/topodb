# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval real: migración idempotente con PREPARE ejecutada dos veces por la sesión en MySQL/MariaDB.
# ruff: noqa: S106, S608
import functools
from dataclasses import replace

import pytest

pytest.importorskip("tdb_session")
from tdb_contracts import Action, Environment, Policy, Risk  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_session import Confirmation, OnFailure, RunStatus, Scope, open_session  # noqa: E402
from tdb_tunnel import make_tunnel  # noqa: E402
from test_session_eval import MemoryKeyring  # noqa: E402

pytestmark = pytest.mark.eval

ENV = Environment(name="eval-prod", color="red", policy="prod")
POLICY = Policy(
    name="prod",
    rules=(
        (Risk.DELETE_WITHOUT_WHERE, Action.BLOCK),
        (Risk.UPDATE_WITHOUT_WHERE, Action.BLOCK),
        (Risk.DROP, Action.BLOCK),
        (Risk.TRUNCATE, Action.BLOCK),
        (Risk.DDL, Action.CONFIRM_TYPING_NAME),
        (Risk.SELECT_WITHOUT_WHERE_OR_LIMIT, Action.CONFIRM),
    ),
)
TABLE = "tdb_eval_prep_items"


def _block(kind: str, name: str, ddl: str, other: str = "DO 1") -> str:
    source = "columns" if kind == "column" else "statistics"
    column = "column_name" if kind == "column" else "index_name"
    return (
        f"-- {kind} {name}: solo si falta\n"
        f"SET @t := '{TABLE}';\n"
        f"SET @c := (SELECT COUNT(*) FROM information_schema.{source}"
        f" WHERE table_schema = DATABASE() AND table_name = @t AND {column} = '{name}');\n"
        f"SET @s := IF(@c = 0, '{ddl}', '{other}');\n"
        "PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;\n"
    )


SCRIPT = _block(
    "column",
    "x",
    f"ALTER TABLE {TABLE} ADD COLUMN x double(24,8) DEFAULT NULL, ADD INDEX ix_x (x)",
) + _block(
    "index",
    "ix_y",
    f"CREATE INDEX ix_y ON {TABLE} (y)",
    "SELECT ''ya existe'' AS aviso",
)


def _go(session, script, **kw):
    plan = session.plan(script, Scope.ALL)
    done = session.run(plan, Confirmation(plan.plan_id, ENV.name), **kw).wait(60)
    assert done is not None, "la ejecución no terminó"
    return plan, done


def _rows(session, sink, query):
    sink.clear()
    _go(session, query)
    result = next(e.result for e in sink if type(e).__name__ == "StatementFinished")
    return result.fetch(10).rows


@pytest.mark.parametrize("engine", ["mysql", "mariadb"])
@pytest.mark.timeout(120)
def test_session_prepared_idempotent_script(engine, make_conn, eval_env, sql, record):
    conn = replace(make_conn(engine, "ssh", secret_ref=f"tdb/eval-{engine}"), environment=ENV.name)
    store = SecretStore(MemoryKeyring())
    store.set(conn.secret_ref, sql.password)
    sink: list = []
    tunnel = functools.partial(make_tunnel, ssh_bin=eval_env.ssh_bin)
    setup = Policy(name="prod", rules=((Risk.DROP, Action.ALLOW),))
    common = {"secrets": store, "tunnel_factory": tunnel, "connect_timeout": 15.0}
    with open_session(conn, ENV, setup, **common) as admin:
        _, made = _go(
            admin,
            f"DROP TABLE IF EXISTS {TABLE}; CREATE TABLE {TABLE} (id INT PRIMARY KEY, y INT)",
        )
        assert made.status is RunStatus.COMPLETED, made.message
    with open_session(conn, ENV, POLICY, on_event=sink.append, **common) as session:
        first_plan, first = _go(session, SCRIPT)
        _, second = _go(session, SCRIPT)
        alone = session.plan(SCRIPT, Scope.CURSOR, cursor=SCRIPT.index("EXECUTE st") + 1)
        dropper = session.plan(
            _block("column", "z", f"ALTER TABLE {TABLE} ADD z INT", f"DROP TABLE {TABLE}"),
            Scope.ALL,
        )
        # El PREPARE falla en el servidor: con «continuar» no puede enviarse su EXECUTE.
        _, broken = _go(
            session,
            "PREPARE st FROM 'INSERT INTO tdb_eval_prep_missing VALUES (1)'; EXECUTE st",
            on_failure=OnFailure.CONTINUE,
        )
        added = _rows(
            session,
            sink,
            "SELECT (SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = "
            f"DATABASE() AND table_name = '{TABLE}' AND column_name = 'x'), "
            "(SELECT COUNT(DISTINCT index_name) FROM information_schema.statistics WHERE "
            f"table_schema = DATABASE() AND table_name = '{TABLE}' "
            "AND index_name IN ('ix_x', 'ix_y'))",
        )
    record.check(
        f"session_prepared_{engine}",
        {
            "confirm_by_name": int(first_plan.action is Action.CONFIRM_TYPING_NAME),
            "first_ok": int(first.status is RunStatus.COMPLETED),
            "second_ok": int(second.status is RunStatus.COMPLETED),
            "errors": sum(r.error is not None for r in (*first.reports, *second.reports)),
            "column_once": int(added[0][0]),
            "indexes": int(added[0][1]),
            "cursor_blocked": int(alone.blocked),
            "drop_branch_blocked": int(dropper.blocked),
            "aborted_before_execute": int(len(broken.reports) == 1 and "depende" in broken.message),
        },
        {
            "confirm_by_name": ("==", 1),
            "first_ok": ("==", 1),
            "second_ok": ("==", 1),
            "errors": ("==", 0),
            "column_once": ("==", 1),
            "indexes": ("==", 2),
            "cursor_blocked": ("==", 1),
            "drop_branch_blocked": ("==", 1),
            "aborted_before_execute": ("==", 1),
        },
    )
