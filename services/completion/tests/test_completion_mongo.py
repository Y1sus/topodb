# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de completion para MongoDB: contextos, quoting, robustez, caché y oráculo del driver.
import sys
from pathlib import Path

import pytest
from tdb_completion import Completion, CompletionKind, MemoryCatalog, complete
from tdb_contracts import Engine

EVALS = Path(__file__).parents[1] / "evals"
sys.path.insert(0, str(EVALS))

import make_mongo_corpus as GEN  # noqa: E402
import mongo_evals as MON  # noqa: E402

E = Engine.MONGODB
K = CompletionKind
CAT = MemoryCatalog(
    {
        "app": {
            "users": ["_id", "name", "e-mail", "mi campo", 'co"mi', "a\\b", "nue\nva", "class"],
            "orders": ["_id", "total"],
            "mi-coleccion": ["_id"],
            "audit.log": ["_id"],
        },
        "otra": {"events": ["_id", "kind"]},
    },
    default="app",
)


def run(text: str, catalog=CAT, **kw) -> list[Completion]:
    i = text.index("|")
    return complete(text[:i] + text[i + 1 :], i, catalog, E, **kw)


def ins(text: str, **kw) -> list[str]:
    return [c.insert for c in run(text, **kw)]


def test_mongodb_ya_no_cae_en_la_ruta_sql():
    assert "SELECT" not in ins("|") and "db" in ins("|")
    assert ins("sel|") == []
    assert ins("SELECT * FROM |") == []
    assert all(c.kind not in (K.DATABASE,) for c in run("db.|"))
    assert not any("`" in c.insert for c in run("db.users.find({|", limit=200))


def test_inicio_y_show():
    assert ins("|") == ["db", "show"]
    assert sorted(ins("show |")) == ["collections", "databases", "dbs", "tables"]
    assert ins("show dbs |") == []


def test_base_colecciones_y_metodos_con_kind_y_detail():
    out = {c.insert: c for c in run("db.|", limit=200)}
    assert out["users"].kind is K.TABLE and out["users"].detail == "colección"
    assert out["getSiblingDB"].kind is K.FUNCTION and out["getSiblingDB"].detail == "método de base"
    assert "mi-coleccion" not in out
    assert "audit.log" in out
    assert ins("db.getSiblingDB('otra').|")[0] == "events"


def test_replace_start_apunta_al_prefijo():
    out = run("db.users.fi|")
    assert out and all(c.replace_start == 9 for c in out)
    out = run("db.users.find({nam|")
    assert [c.insert for c in out] == ["name"] and out[0].replace_start == 15
    assert out[0].kind is K.COLUMN and out[0].detail == "users"


def test_claves_con_caracteres_raros_se_entrecomillan_con_comillas_dobles():
    got = ins("db.users.find({|", limit=200)
    assert '"e-mail"' in got and '"mi campo"' in got
    assert '"co\\"mi"' in got and '"a\\\\b"' in got and '"nue\\nva"' in got
    assert "class" in got
    assert not any(x.startswith("`") for x in got)


def test_ventana_enorme_conserva_offsets_originales():
    pad = "db.orders.find({})\n" * 5000
    text = pad + "db.users.find({nam"
    out = complete(text, len(text), CAT, E)
    assert [c.insert for c in out] == ["name"]
    assert out[0].replace_start == len(text) - 3


def test_entradas_invalidas_no_lanzan():
    assert complete(None, 0, CAT, E) == []  # type: ignore[arg-type]
    assert complete("db.", 3, CAT, E, limit=0) == []
    assert complete("db.", 3, CAT, E, limit=True) == []  # type: ignore[arg-type]
    assert complete("db.", -9, CAT, E) == complete("db.", 0, CAT, E)
    assert complete("db.", 10**9, CAT, E) == complete("db.", 3, CAT, E)
    assert len(complete("db.", 3, CAT, E, limit=2)) == 2


@pytest.mark.parametrize(
    "text",
    [
        "db.users.find({a: '|",
        "db.users.find({ /* x|",
        "db.users.find({ // x|",
        "db.users.find({a: /x|",
        'db.getSiblingDB("a|',
        "db.users.find({0|",
        "db.users.find({a: 1})}|",
        'db.users.find({"|',
    ],
)
def test_nada_en_literales_ni_tras_cierres_sin_par(text):
    assert ins(text) == []


@pytest.mark.parametrize(
    "text",
    ["db.users.find({|", "db.users.aggregate([{|", "db.users.find({}).|", "db.|", "show |"],
)
def test_catalogo_se_consulta_una_vez_por_llamada(text):
    cnt = MON._Counting()
    i = text.index("|")
    complete(text[:i] + text[i + 1 :], i, cnt, E)
    assert len(cnt.calls) == len(set(cnt.calls))


def test_sql_no_cambia_con_el_soporte_de_mongodb():
    cat = MemoryCatalog({"tienda": {"clientes": ["id", "rfc"]}})
    for eng in (Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL):
        out = complete("SELECT * FROM cli", 17, cat, eng)
        assert [c.insert for c in out][:1] == ["clientes"]


def test_oraculo_metodos_exactos_igual_a_lo_que_acepta_el_driver():
    for name, _, _ in MON.CONTEXTS:
        assert MON.accepted_methods(name) == MON.suggested_methods(name), name


def test_oraculo_operadores_y_nombres():
    checks = MON.oracle_checks()
    assert [k for k, v in checks.items() if not v] == []


def test_corpus_mongo_coincide_con_el_generador():
    for name, content in GEN.render().items():
        assert (EVALS / "corpus_mongo" / name).read_text(encoding="utf-8") == content, name


def test_corpus_mongo_cubre_todos_los_modos():
    _, cases = MON.load_corpus()
    assert {c["mode"] for c in cases} == {"top1", "ordered", "set", "contains", "absent", "empty"}
    assert len({c["id"] for c in cases}) == len(cases) >= 150


@pytest.mark.timeout(10)
def test_eval_mongo_supera_umbral_y_es_determinista():
    a, b = MON.checks(80, 15), MON.checks(80, 15)
    assert a == b
    assert [k for k, v in a.items() if not v] == []


@pytest.mark.timing
def test_rendimiento_mongo_p95_bajo_30ms():
    assert MON.perf()["mongo_p95_ms"] < MON.P95_MS
