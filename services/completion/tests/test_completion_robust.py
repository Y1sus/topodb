# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Robustez: basura, cursor fuera de rango, catálogos rotos, ventana de 1 MB, determinismo y límites.
# ruff: noqa: S311, S608
import random
import time

import pytest
from completion_support import TIENDA, Raising, Weird, mark, run
from tdb_completion import Catalog, Completion, CompletionKind, MemoryCatalog, complete
from tdb_contracts import Engine

ENGS = list(Engine)


@pytest.mark.parametrize("eng", ENGS)
def test_completion_basura_aleatoria_no_lanza(eng):
    rng = random.Random(7)
    alphabet = "SELECT FROM WHERE JOIN ON ;'\"`-/*#$()., \n\\á中\x00ab01"
    for _ in range(300):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
        for cur in (0, len(text) // 2, len(text)):
            out = complete(text, cur, TIENDA, eng)
            assert isinstance(out, list)
            assert all(isinstance(c, Completion) for c in out)


@pytest.mark.parametrize("cur", [-10, -1, 0, 5, 10**9])
def test_completion_cursor_fuera_de_rango_se_recorta(cur):
    text = "SELECT * FROM cli"
    exp = complete(text, max(0, min(cur, len(text))), TIENDA, Engine.MYSQL)
    assert complete(text, cur, TIENDA, Engine.MYSQL) == exp


def test_completion_cursor_no_entero_o_texto_no_str():
    assert complete(None, 0, TIENDA, Engine.MYSQL) == []  # type: ignore[arg-type]
    assert complete("SELECT", "x", TIENDA, Engine.MYSQL) == []  # type: ignore[arg-type]
    assert complete("SELECT", 0, TIENDA, "oracle") == []  # type: ignore[arg-type]


def test_completion_texto_vacio():
    assert [c.insert for c in complete("", 0, TIENDA, Engine.MYSQL)][:2] == [
        "SELECT",
        "INSERT INTO",
    ]


def test_completion_catalogo_que_lanza_se_ignora():
    out = run("SELECT * FROM cli|", Engine.MYSQL, Raising())
    assert out == []
    out = run("SELECT em| FROM clientes", Engine.MYSQL, Raising())
    assert all(c.kind != CompletionKind.COLUMN for c in out)
    assert [c.insert for c in run("sel|", Engine.MYSQL, Raising())][:1] == ["SELECT"]
    assert run("SELECT COU| FROM clientes", Engine.MYSQL, Raising())[0].insert == "COUNT"
    assert run("SELECT c.TO| FROM clientes c", Engine.POSTGRESQL, Raising()) == []


def test_completion_catalogo_con_basura_y_duplicados():
    out = run("SELECT | FROM clientes", Engine.MYSQL, Weird())
    cols = [c.insert for c in out if c.kind == CompletionKind.COLUMN]
    assert cols == ["id", "email"]
    tabs = [c.insert for c in run("SELECT * FROM |", Engine.MYSQL, Weird())]
    assert tabs == ["pedidos", "clientes"]


def test_completion_catalogo_vacio():
    empty = MemoryCatalog({})
    assert run("SELECT * FROM |", Engine.MYSQL, empty) == []
    assert run("SELECT c.| FROM clientes c", Engine.MYSQL, empty) == []
    assert [c.insert for c in run("sel|", Engine.MYSQL, empty)][:1] == ["SELECT"]


def test_completion_catalogo_incompleto_columnas_no_cargadas():
    cat = MemoryCatalog({"tienda": {"clientes": [], "pedidos": ["id", "total"]}})
    assert run("SELECT c.| FROM clientes c", Engine.MYSQL, cat) == []
    out = run("SELECT | FROM clientes c, pedidos p", Engine.MYSQL, cat)
    assert [c.insert for c in out][:2] == ["id", "total"]


def test_completion_catalogo_protocolo_minimo():
    class Mini:
        def databases(self):
            return ("a",)

        def tables(self, database=None):
            return ("t",)

        def columns(self, table, database=None):
            return ("c",)

    cat: Catalog = Mini()
    assert [c.insert for c in run("SELECT * FROM |", Engine.MYSQL, cat)] == ["t", "a"]


def test_completion_catalogo_consulta_una_vez_por_llamada():
    calls = []

    class Spy:
        def databases(self):
            calls.append("d")
            return ["x"]

        def tables(self, database=None):
            calls.append(("t", database))
            return ["t"]

        def columns(self, table, database=None):
            calls.append(("c", table))
            return ["a"]

    run("SELECT | FROM t, t t2", Engine.MYSQL, Spy())
    assert len(calls) == len(set(map(str, calls)))


def test_completion_determinismo():
    texts = [
        "SELECT * FROM cli|",
        "SELECT | FROM clientes c JOIN pedidos p ON 1",
        "sel|",
        "SELECT c.| FROM clientes c",
    ]
    for t in texts:
        first = run(t, Engine.POSTGRESQL)
        for _ in range(5):
            assert run(t, Engine.POSTGRESQL) == first


def test_completion_orden_del_catalogo_no_cambia_el_resultado():
    a = MemoryCatalog({"d": {"t": ["b1", "a1", "c1"], "u": ["a2"]}})
    b = MemoryCatalog({"d": {"u": ["a2"], "t": ["c1", "b1", "a1"]}})
    for text in ("SELECT | FROM t, u", "SELECT * FROM |"):
        assert run(text, Engine.MYSQL, a) == run(text, Engine.MYSQL, b)


def test_completion_sin_duplicados():
    for text in (
        "SELECT | FROM clientes, pedidos",
        "SELECT * FROM |",
        "SELECT * FROM clientes |",
        "|",
    ):
        out = run(text, Engine.POSTGRESQL, limit=500)
        keys = [(c.kind, c.insert) for c in out]
        assert len(keys) == len(set(keys))


def test_completion_limit():
    assert len(run("SELECT | FROM clientes", Engine.MYSQL)) == 30
    assert len(run("SELECT | FROM clientes", Engine.MYSQL, limit=3)) == 3
    assert run("SELECT | FROM clientes", Engine.MYSQL, limit=0) == []
    assert run("SELECT | FROM clientes", Engine.MYSQL, limit=-4) == []
    assert len(run("SELECT | FROM clientes", Engine.MYSQL, limit=1000)) > 100


def test_completion_un_megabyte_de_texto_conserva_offsets():
    text = "SELECT 1; " * 100_000 + "SELECT * FROM cli"
    out = complete(text, len(text), TIENDA, Engine.MYSQL)
    assert [c.insert for c in out][:1] == ["clientes"]
    assert out[0].replace_start == len(text) - 3
    one_stmt = "SELECT " + "a, " * 400_000 + "cli"
    assert isinstance(complete(one_stmt, len(one_stmt), TIENDA, Engine.MYSQL), list)
    assert complete("x" * 1_000_000, 500_000, TIENDA, Engine.POSTGRESQL) is not None


@pytest.mark.timing
def test_completion_un_megabyte_de_texto_es_rapido():
    text = "SELECT 1; " * 100_000 + "SELECT * FROM cli"
    t0 = time.perf_counter()
    complete(text, len(text), TIENDA, Engine.MYSQL)
    assert time.perf_counter() - t0 < 0.5


def test_completion_cursor_en_medio_de_un_texto_enorme():
    text = "SELECT 1;\n" * 60_000 + "SELECT * FROM cli\nWHERE x = 1;\n" + "SELECT 2;\n" * 60_000
    pos = text.index("cli") + 3
    out = complete(text, pos, TIENDA, Engine.MYSQL)
    assert out and out[0].insert == "clientes" and out[0].replace_start == pos - 3


def test_completion_anidamiento_profundo():
    text = "SELECT " + "(" * 5000 + "cli"
    assert isinstance(complete(text, len(text), TIENDA, Engine.MYSQL), list)
    text = "SELECT " + ")" * 5000 + "cli"
    assert isinstance(complete(text, len(text), TIENDA, Engine.MYSQL), list)


def test_completion_replace_start_apunta_al_prefijo():
    cases = {
        "SELECT * FROM cli|": 14,
        "SELECT * FROM tienda.cli|": 21,
        "SELECT `raz| FROM clientes": 7,
        "SELECT c.em| FROM clientes c": 9,
        "sel|": 0,
        "SELECT * FROM |": 14,
    }
    for text, start in cases.items():
        out = run(text, Engine.MYSQL)
        assert out and {c.replace_start for c in out} == {start}, text


def test_completion_kind_y_detalle():
    out = run("SELECT c.em| FROM clientes c", Engine.MYSQL)
    assert out[0].kind is CompletionKind.COLUMN and out[0].detail == "clientes"
    out = run("SELECT * FROM rh.emp|", Engine.MYSQL)
    assert out[0].kind is CompletionKind.TABLE and out[0].detail == "tabla de rh"
    out = run("SELECT * FROM r|", Engine.MYSQL)
    assert out[0].kind is CompletionKind.DATABASE
    assert run("SELECT COU| FROM x", Engine.MYSQL)[0].kind is CompletionKind.FUNCTION
    assert run("sel|", Engine.MYSQL)[0].kind is CompletionKind.KEYWORD


def test_completion_mariadb_igual_a_mysql():
    for t in (
        "SELECT * FROM cli|",
        "SELECT c.| FROM clientes c",
        "sel|",
        "SELECT `raz| FROM clientes",
    ):
        assert run(t, Engine.MARIADB) == run(t, Engine.MYSQL)


def test_completion_resultado_en_orden_y_con_cursor_entre_mayusculas():
    out = run("select * FROM Cli|", Engine.MYSQL)
    assert out[0].insert == "clientes"
    t, c = mark("SELECT * FROM cli|entes")
    assert complete(t, c, TIENDA, Engine.MYSQL)[0].insert == "clientes"
