# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Autocompletado de PostgreSQL con esquemas no públicos: el esquema ocupa el nivel «base».
from __future__ import annotations

import pytest
from fake_session import FakeFactory
from tdb_completion import CompletionKind, complete
from tdb_contracts import Engine
from tdb_tui.autocomplete import SessionCatalog
from tui_helpers import SIZE, gate_sample, make_app, open_conn, run

PG, MY, MG = "prod", "loc", "mg"


def sync_catalog(session):
    return SessionCatalog(session, lambda fn, ok, err: ok(fn()), lambda: None, lambda m: None)


def labels(cat, text, engine=Engine.POSTGRESQL):
    """Pide dos veces: la primera dispara las cargas (síncronas aquí) y la segunda las usa."""
    for _ in range(3):
        items = complete(text, len(text), cat, engine)
    return [(c.label, c.kind) for c in items]


async def session_of(app, pilot, conn_id):
    await open_conn(app, pilot, conn_id)
    return app.sessions[conn_id]


def test_pg_databases_son_los_esquemas_de_la_base_activa_y_no_las_bases(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await session_of(app, pilot, PG)
            antes = list(s.calls)
            cat = sync_catalog(s)
            assert cat.databases() == []
            assert cat.databases() == ["public", "facturas"]
            nuevas = s.calls[len(antes) :]
            assert "list_databases" not in nuevas and "list_schemas" in nuevas

    run(go())


def test_pg_tablas_de_un_esquema_no_publico_y_sus_columnas_usan_el_esquema(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await session_of(app, pilot, PG)
            s.views["facturas"] = ["v_inv"]
            cat = sync_catalog(s)
            cat.tables("facturas")
            assert cat.tables("facturas") == ["invoices", "v_inv"]
            cat.tables(None)
            assert cat.tables(None) == ["users", "orders"]  # las de public no se mezclan
            cat.columns("invoices", "facturas")
            assert ("describe", "facturas") in s.scopes
            assert ("list_tables", "facturas") in s.scopes and (
                "list_views",
                "facturas",
            ) in s.scopes

    run(go())


@pytest.mark.parametrize(
    ("text", "esperado"),
    gate_sample(
        [
            ("SELECT * FROM fact", [("facturas", CompletionKind.DATABASE)]),
            ("SELECT * FROM facturas.inv", [("invoices", CompletionKind.TABLE)]),
            ("SELECT * FROM facturas.v_", [("v_inv", CompletionKind.TABLE)]),
            ("SELECT * FROM public.us", [("users", CompletionKind.TABLE)]),
            ("SELECT facturas.invoices.", None),
        ],
        5,
    ),
)
def test_pg_el_completador_sugiere_esquemas_y_las_tablas_del_esquema_escrito(
    tmp_path, text, esperado
):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await session_of(app, pilot, PG)
            s.views["facturas"] = ["v_inv"]
            got = labels(sync_catalog(s), text)
            if esperado is None:
                assert got == [] or all(k is not CompletionKind.TABLE for _, k in got)
            else:
                for item in esperado:
                    assert item in got

    run(go())


def test_pg_columnas_de_tabla_calificada_con_esquema(tmp_path):
    from tdb_contracts import Column

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await session_of(app, pilot, PG)
            s.columns["invoices"] = [Column("folio", "int"), Column("total", "numeric")]
            got = labels(
                sync_catalog(s), "SELECT * FROM facturas.invoices WHERE facturas.invoices.fo"
            )
            assert ("folio", CompletionKind.COLUMN) in got

    run(go())


@pytest.mark.parametrize("conn_id", [MY, MG])
def test_mysql_y_mongo_siguen_pidiendo_list_databases(tmp_path, conn_id):
    from test_tui_mongo import MONGO
    from tui_helpers import POLICIES, write_config

    async def go():
        cfg = write_config(tmp_path / "cfgm", MONGO, POLICIES)
        app = make_app(tmp_path, FakeFactory(), config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            s = await session_of(app, pilot, conn_id)
            antes = len(s.calls)
            cat = sync_catalog(s)
            cat.databases()
            assert cat.databases() == ["app", "other"]
            assert "list_schemas" not in s.calls[antes:]

    run(go())


def test_pg_las_cargas_siguen_serializadas_una_a_la_vez(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await session_of(app, pilot, PG)
            jobs: list = []
            cat = SessionCatalog(
                s, lambda fn, ok, err: jobs.append((fn, ok, err)), lambda: None, lambda m: None
            )
            cat.databases()
            cat.tables("facturas")
            cat.columns("invoices", "facturas")
            assert len(jobs) == 1  # solo la primera en vuelo
            fn, ok, _ = jobs.pop()
            ok(fn())
            assert len(jobs) == 1  # al terminar sale la siguiente
            fn, ok, _ = jobs.pop()
            ok(fn())
            assert len(jobs) == 1
            assert cat.databases() == ["public", "facturas"]

    run(go())


def test_pg_session_busy_en_list_schemas_reintenta_y_otro_error_se_avisa(tmp_path):
    from tdb_session import SessionBusy

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            s = await session_of(app, pilot, PG)
            errors: list[str] = []
            jobs: list = []
            cat = SessionCatalog(
                s, lambda fn, ok, err: jobs.append((fn, ok, err)), lambda: None, errors.append
            )
            cat.databases()
            _, _, err = jobs.pop()
            err(SessionBusy("ocupada"))
            assert errors == [] and cat.busy_skips == 1
            cat.databases()  # se vuelve a pedir
            assert len(jobs) == 1
            _, _, err = jobs.pop()
            err(RuntimeError("boom"))
            assert len(errors) == 1
            cat.databases()
            assert jobs == []  # fallo firme: no se reintenta en bucle

    run(go())
