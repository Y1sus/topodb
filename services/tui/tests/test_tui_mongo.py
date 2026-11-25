# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# MongoDB en la tui: EXPLAIN por envoltura, diff de esquema rechazado, textos, editor y exportación.
import csv
import io
import json

import pytest
from fake_session import FakeFactory
from tdb_contracts import Column, Connection, Engine, StatementKind
from tdb_session.api import ExportFormat, Scope
from tdb_tui.diff_screen import SchemaDiffScreen, SchemaPickModal
from tdb_tui.explain import (
    MONGO_ONLY_READS,
    mongo_body,
    mongo_explain,
    mongo_explain_text,
    pick_mongo,
)
from tdb_tui.export_screen import ExportAllModal
from tdb_tui.model import columns_word, editor_language, select_100, tables_word
from tdb_tui.screens import ChoiceModal
from tdb_tui.widgets import NodeData
from textual.widgets import Select
from tui_helpers import (
    CONNECTIONS,
    POLICIES,
    SIZE,
    make_app,
    make_store,
    notices,
    open_conn,
    run,
    settle,
    wait_for,
    wait_screen,
    write_config,
)

MONGO = (
    CONNECTIONS
    + """
[[connections]]
id = "mg"
name = "Mongo Local"
folder = "Local"
engine = "mongodb"
host = "127.0.0.1"
port = 27017
user = "root"
environment = "local"
secret_ref = "tdb/mg"

[[connections]]
id = "mgp"
name = "Mongo Prod"
folder = "Production"
engine = "mongodb"
host = "10.0.0.9"
port = 27017
user = "app"
environment = "production"
secret_ref = "tdb/mgp"
"""
)
DOCS = [("a1", "Ana", "Lima"), ("a2", "Bob", None)]
DOC_COLS = (Column("_id", "string"), Column("name", "string"), Column("address.city", "string"))


def mongo_app(tmp_path, **opts):
    cfg = write_config(tmp_path / "cfgm", MONGO, POLICIES)
    return make_app(tmp_path, FakeFactory(session_opts=opts), config_path=cfg)


def conn(engine=Engine.MONGODB):
    return Connection("c", "C", engine, "h", 1, "u", environment="local")


# ------------------------------------------------------------------ unidades


@pytest.mark.parametrize(
    ("texto", "analyze", "esperado"),
    [
        ("db.users.find({a: 1})", False, 'db.users.find({a: 1}).explain("queryPlanner")'),
        ("db.users.find({a: 1});", True, 'db.users.find({a: 1}).explain("executionStats")'),
        (
            "// c\n db.u.find({}).limit(5) // fin",
            False,
            'db.u.find({}).limit(5).explain("queryPlanner")',
        ),
        ("/* x */ db.u.find({}) /* y */ ;", False, 'db.u.find({}).explain("queryPlanner")'),
        ("db.u.find({}).toArray()", False, 'db.u.find({}).explain("queryPlanner")'),
        ("db.u.find({}).pretty().toArray();", True, 'db.u.find({}).explain("executionStats")'),
        ('db.u.find({u: "a//b;"})', False, 'db.u.find({u: "a//b;"}).explain("queryPlanner")'),
        (
            "db.u.aggregate([{$match: {a: 1}}])",
            True,
            'db.u.aggregate([{$match: {a: 1}}]).explain("executionStats")',
        ),
        (
            'db.getCollection("a.b").find({})',
            False,
            'db.getCollection("a.b").find({}).explain("queryPlanner")',
        ),
    ],
)
def test_envuelve_lecturas_con_explain(texto, analyze, esperado):
    assert mongo_explain_text(texto, analyze=analyze) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        "db.u.deleteMany({a: 1})",
        "db.u.findOne({})",
        "db.u.insertOne({a: 1})",
        "show collections",
        "db.getCollectionNames()",
        "db.u.explain().find({})",
        'db.u.find({}).explain("queryPlanner")',
        "db.u.drop()",
        "// solo comentario",
        "",
    ],
)
def test_no_envuelve_lo_que_no_es_find_ni_aggregate(texto):
    assert mongo_explain_text(texto, analyze=False) == ""


def test_nunca_antepone_explain_sql():
    for analyze in (False, True):
        assert (
            not mongo_explain_text("db.u.find({})", analyze=analyze).upper().startswith("EXPLAIN")
        )


def test_mongo_body_quita_bordes_pero_no_el_interior():
    assert mongo_body("  // a\n db.u.find({ // k\n a: 1 }); // z") == "db.u.find({ // k\n a: 1 })"


def test_etiquetas_y_select_100_por_motor():
    assert (tables_word(Engine.MONGODB), columns_word(Engine.MONGODB)) == ("colecciones", "campos")
    assert (tables_word(Engine.MYSQL), columns_word(Engine.POSTGRESQL)) == ("tablas", "columnas")
    assert (editor_language(Engine.MONGODB), editor_language(Engine.MYSQL)) == ("javascript", "sql")
    assert select_100(conn(), "users", None) == 'db.getCollection("users").find({}).limit(100);\n'
    assert select_100(conn(), 'a"b.c', "otra") == (
        'db.getSiblingDB("otra").getCollection("a\\"b.c").find({}).limit(100);\n'
    )
    assert (
        select_100(conn(Engine.MYSQL), "users", "app") == "SELECT * FROM `app`.`users` LIMIT 100;\n"
    )


# ------------------------------------------------------------------------ UI


def _script():
    return (
        "db.users.find({a: 1})\ndb.users.deleteMany({a: 1})\ndb.users.aggregate([{$match: {b: 2}}])"
    )


def test_f7_envuelve_con_query_planner_y_usa_el_flujo_normal(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "mg", text=_script())
            ed.move_cursor((0, 4))
            await pilot.press("f7")
            await wait_for(lambda: app.sessions["mg"].run_calls, pilot)
            await settle(app, pilot)
            s = app.sessions["mg"]
            assert s.plan_calls[-1].script == 'db.users.find({a: 1}).explain("queryPlanner")'
            assert s.plan_calls[-1].scope is Scope.ALL
            assert len(s.run_calls) == 1
            assert not any(t.upper().startswith("EXPLAIN") for t in s.executed)
            assert s.executed == ['db.users.find({a: 1}).explain("queryPlanner")']

    run(go())


def test_f7_en_otra_sentencia_y_aggregate(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "mg", text=_script())
            ed.move_cursor((2, 3))
            await pilot.press("f7")
            await wait_for(lambda: app.sessions["mg"].run_calls, pilot)
            await settle(app, pilot)
            assert app.sessions["mg"].executed == [
                'db.users.aggregate([{$match: {b: 2}}]).explain("queryPlanner")'
            ]

    run(go())


def test_shift_f7_pide_aviso_y_ejecuta_execution_stats(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "mg", text=_script())
            ed.move_cursor((0, 4))
            await pilot.press("shift+f7")
            modal = await wait_screen(app, pilot, ChoiceModal, "#yes")
            assert "db.users.find" in " ".join(str(w.render()) for w in modal.query("Static"))
            await pilot.click("#yes")
            await wait_for(lambda: app.sessions["mg"].run_calls, pilot)
            await settle(app, pilot)
            assert app.sessions["mg"].executed == [
                'db.users.find({a: 1}).explain("executionStats")'
            ]

    run(go())


def test_shift_f7_cancelado_no_ejecuta(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "mg", text=_script())
            ed.move_cursor((0, 4))
            await pilot.press("shift+f7")
            await wait_screen(app, pilot, ChoiceModal, "#no")
            await pilot.click("#no")
            await settle(app, pilot)
            s = app.sessions["mg"]
            assert s.run_calls == [] and s.executed == []
            assert any("cancelado" in m for m in notices(app, "warning"))

    run(go())


@pytest.mark.parametrize("key", ["f7", "shift+f7"])
@pytest.mark.parametrize(
    "texto",
    [
        "db.users.deleteMany({a: 1})",
        "db.users.updateOne({a: 1}, {$set: {b: 2}})",
        "db.users.insertOne({a: 1})",
        "db.users.drop()",
        'db.users.aggregate([{$out: "x"}])',
        'db.users.aggregate([{$merge: {into: "x"}}])',
        "db.users.findOne({})",
        "show collections",
        "var x = 1",
    ],
)
def test_escrituras_y_no_lecturas_se_rechazan_sin_ejecutar(tmp_path, key, texto):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "mg", text=texto)
            ed.move_cursor((0, 2))
            await pilot.press(key)
            await wait_for(
                lambda: any("EXPLAIN no aplica" in m for m in notices(app, "warning")), pilot
            )
            await settle(app, pilot)
            s = app.sessions["mg"]
            assert s.run_calls == [] and s.executed == []
            assert not isinstance(app.screen, ChoiceModal)
            assert not any(c.script.upper().startswith("EXPLAIN") for c in s.plan_calls)

    run(go())


def test_mongo_explain_separa_como_mongoparse_y_pide_una_sola_sentencia(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg", text="")
            s = app.sessions["mg"]
            script = _script()
            # seleccionar las dos primeras líneas: dos sentencias
            hi = script.index("\ndb.users.aggregate")
            assert "una sola" in mongo_explain(s, script, 0, hi, 0, analyze=False).error
            # una sola, seleccionada entera
            one = mongo_explain(s, script, 0, script.index("\n"), 0, analyze=False)
            assert one.text == 'db.users.find({a: 1}).explain("queryPlanner")'
            # cursor sobre la escritura
            w = mongo_explain(s, script, 0, 0, script.index("deleteMany"), analyze=True)
            assert w.error == MONGO_ONLY_READS
            # cursor antes de la primera sentencia con comentario previo
            lead = "// hola\n\ndb.users.find({})"
            assert pick_mongo(s, lead, 0, 0, 0).text.endswith("db.users.find({})")
            assert pick_mongo(s, "   ", 0, 0, 1).error
            assert pick_mongo(s, "db.a.find({}); db.b.find({})", 0, 0, 22).text == "db.b.find({})"
            assert pick_mongo(s, "db.a.find({})\n\n\n", 0, 0, 15).text == "db.a.find({})"
            assert pick_mongo(s, "db.a.find({})", 0, 0, 5).kind is StatementKind.SELECT

    run(go())


def test_si_el_texto_envuelto_no_se_vuelve_a_analizar_como_lectura_falla_cerrado(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg", text="")
            s = app.sessions["mg"]
            # regex con comillas: el recorte léxico de la envoltura puede equivocarse; la
            # validación posterior debe impedir ejecutar algo distinto
            got = mongo_explain(s, "db.u.find({a: /[\"']\\//}) // x", 0, 0, 3, analyze=False)
            assert got.error or got.text.endswith('.explain("queryPlanner")')

    run(go())


# ------------------------------------------------------------------ diff


def test_diff_con_editor_mongodb_avisa_y_no_abre_nada(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg")
            await pilot.press("ctrl+shift+d")
            await pilot.pause()
            assert not isinstance(app.screen, (SchemaPickModal, SchemaDiffScreen))
            assert any(
                "Comparar esquemas no aplica a MongoDB" in m for m in notices(app, "warning")
            )
            assert app.sessions["mg"].snapshot_calls == []

    run(go())


def test_diff_con_mongo_y_sql_abiertos_solo_ofrece_sql_y_rechaza_mezclas(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg")
            await open_conn(app, pilot, "loc")
            await app.action_new_tab("", "loc")
            app.action_schema_diff()
            modal = await wait_screen(app, pilot, SchemaPickModal, "#sd-ok")
            offered = {str(v) for _, v in modal.query(Select).first()._options}
            assert "loc" in offered and "mg" not in offered
            await pilot.press("escape")
            await pilot.pause()
            # defensa: una elección con mongo (por API) tampoco lee snapshots
            from types import SimpleNamespace

            for left, right in (("mg", "loc"), ("loc", "mg"), ("mg", "mgp")):
                if right not in app.sessions:
                    await open_conn(app, pilot, right)
                app._diff_chosen(
                    SimpleNamespace(left=left, right=right, left_db=None, right_db=None)
                )
            await settle(app, pilot)
            for cid in ("mg", "loc"):
                assert app.sessions[cid].snapshot_calls == []
            assert sum("no aplica a MongoDB" in m for m in notices(app, "warning")) >= 3
            assert not isinstance(app.screen, SchemaDiffScreen)

    run(go())


def test_diff_solo_con_mongo_abierto_y_sin_activo(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg")
            app.current_conn = None
            app.active_editor().conn_id = None
            app.action_schema_diff()
            await pilot.pause()
            assert not isinstance(app.screen, SchemaPickModal)
            assert any("no aplica a MongoDB" in m for m in notices(app, "warning"))

    run(go())


# ------------------------------------------------------------ editor y árbol


def test_el_editor_resalta_javascript_en_mongo_y_sql_en_el_resto(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "mg")
            assert ed.language == "javascript"
            ed2 = await open_conn(app, pilot, "loc")
            assert ed2.language == "sql" or ed2 is ed
            await app.action_new_tab("select 1", "loc")
            assert app.active_editor().language == "sql"
            await app.action_new_tab("db.a.find({})", "mg")
            assert app.active_editor().language == "javascript"

    run(go())


def test_arbol_dice_colecciones_y_campos_y_el_menu_ofrece_find(tmp_path):
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg")
            await wait_for(lambda: app.ctree.conn_node("mg").children, pilot)
            db = app.ctree.conn_node("mg").children[0]
            db.expand()
            await wait_for(lambda: any("colecciones en" in m for m in notices(app)), pilot)
            table = db.children[0]
            table.expand()
            await wait_for(lambda: any("campos en" in m for m in notices(app)), pilot)
            data = NodeData("table", "users", "mg", "app")
            assert ("select100", "find({}).limit(100) en nuevo editor") in app.menu_items(
                "tree", data, Engine.MONGODB
            )
            assert ("select100", "SELECT * ... LIMIT 100 en nuevo editor") in app.menu_items(
                "tree", data, Engine.MYSQL
            )
            await app._menu_choice("tree", "select100", app.ctree, data)
            assert (
                app.active_editor().text
                == 'db.getSiblingDB("app").getCollection("users").find({}).limit(100);\n'
            )
            assert app.active_editor().language == "javascript"

    run(go())


# ------------------------------------------------------------------ exportar


def flat_app(tmp_path):
    return mongo_app(tmp_path, columns=DOC_COLS, row_data=list(DOCS))


def test_exportar_documentos_aplanados_f2_f3_y_todo(tmp_path):
    async def go():
        app = flat_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg", text="db.users.find({})")
            await pilot.press("f5")
            await settle(app, pilot)
            await wait_for(lambda: app.results.source is not None, pilot)
            assert [c.name for c in app.results.columns] == ["_id", "name", "address.city"]
            await pilot.press("f2")
            await pilot.press("f3")
            await wait_for(
                lambda: len(list((tmp_path / "exports").glob("resultado-*"))) == 2, pilot
            )
            [csv_path] = list((tmp_path / "exports").glob("*.csv"))
            [json_path] = list((tmp_path / "exports").glob("*.json"))
            rows = list(csv.reader(io.StringIO(csv_path.read_text(), newline="")))
            assert rows == [
                ["_id", "name", "address.city"],
                ["a1", "Ana", "Lima"],
                ["a2", "Bob", ""],
            ]
            data = json.loads(json_path.read_text())
            assert data[0] == {"_id": "a1", "name": "Ana", "address.city": "Lima"}
            assert data[1]["address.city"] is None
            app.action_export_all()
            modal = await wait_screen(app, pilot, ExportAllModal, "#ea-path")
            dest = tmp_path / "salida" / "docs.csv"
            modal.query_one("#ea-path").value = str(dest)
            await pilot.click("#ea-ok")
            await wait_for(lambda: app.export_state is None and dest.exists(), pilot)
            await settle(app, pilot)
            s = app.sessions["mg"]
            assert s.export_calls[0].fmt is ExportFormat.CSV
            assert s.plan_calls[-1].script == "db.users.find({})"
            out = list(csv.reader(io.StringIO(dest.read_text(), newline="")))
            assert out == rows

    run(go())


# ------------------------------------------------- EXPLAIN no ensucia el historial


@pytest.mark.parametrize("key", ["f7", "shift+f7"])
def test_explain_de_una_escritura_bloqueada_no_deja_entradas_en_el_historial(tmp_path, key):
    async def go():
        store = make_store(tmp_path)
        cfg = write_config(tmp_path / "cfgm", MONGO, POLICIES)
        app = make_app(tmp_path, FakeFactory(), config_path=cfg, history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mgp", text="db.users.deleteMany({})")
            s = app.sessions["mgp"]
            assert s.plan("db.users.deleteMany({})", Scope.ALL).blocked  # sonda: plan() sí registra
            n = len(list(store.search()))
            await pilot.press(key)
            await wait_for(
                lambda: any("EXPLAIN no aplica" in m for m in notices(app, "warning")), pilot
            )
            await settle(app, pilot)
            assert len(list(store.search())) == n == 1
            assert s.run_calls == [] and s.executed == []

    run(go())


def test_explain_de_un_find_registra_solo_la_ejecucion_del_explain(tmp_path):
    async def go():
        store = make_store(tmp_path)
        cfg = write_config(tmp_path / "cfgm", MONGO, POLICIES)
        app = make_app(tmp_path, FakeFactory(), config_path=cfg, history_store=store)
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "mgp", text="db.users.find({a: 1})")
            ed.move_cursor((0, 4))
            await pilot.press("f7")
            s = app.sessions["mgp"]
            await wait_for(lambda: s.run_calls, pilot)
            await settle(app, pilot)
            found = list(store.search())
            assert [e.text for e in found] == ['db.users.find({a: 1}).explain("queryPlanner")']
            assert [e.outcome.value for e in found] == ["completed"]
            assert [c.script for c in s.plan_calls] == [found[0].text]
            assert s.statements_calls  # la selección usó statements(), no plan()

    run(go())


@pytest.mark.parametrize(
    "texto",
    [
        "db.users.insertOne({a: 1})",
        "db.users.findOne({})",
        "show collections",
        'db.users.aggregate([{$out: "x"}])',
        'db.users.aggregate([{$merge: {into: "x"}}])',
        "db.users.find({}).forEach(printjson)",
        "db.users.find({$where: 'sleep(1000)'})",
        "db.users.drop()",
    ],
)
def test_mongo_explain_rechaza_por_tipo_antes_de_envolver_y_sin_ejecutar(tmp_path, texto):
    # Sabotaje verificado: quitar `pick.kind is not SELECT or pick.risks & _MONGO_BAD` en
    # explain.mongo_explain hace fallar los casos $out, $merge, forEach y $where (el mensaje
    # sería «no se pudo construir...» y habría un segundo statements() del texto envuelto).
    async def go():
        app = mongo_app(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "mg", text="")
            s = app.sessions["mg"]
            before = len(s.statements_calls)
            got = mongo_explain(s, texto, 0, 0, 2, analyze=False)
            assert got.error == MONGO_ONLY_READS and got.text == ""
            assert len(s.statements_calls) == before + 1  # nunca llegó a analizar el envuelto
            assert s.plan_calls == [] and s.run_calls == []

    run(go())
