# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Búsqueda de texto completo: normalización, prefijos, AND implícito y consultas hostiles.
import pytest
from history_support import clock, make
from tdb_contracts import HistoryOutcome
from tdb_history import HistoryStore
from tdb_history.query import fts_query


@pytest.fixture
def store(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite", clock=clock) as s:
        s.record(
            make(
                text="SELECT nombre, año FROM clientes WHERE ciudad = 'Málaga'",
                tables=("clientes",),
            )
        )
        s.record(make(text="UPDATE pedidos SET estado = 'enviado'", tables=("pedidos", "db.items")))
        s.record(make(text="DELETE FROM sesiones", error="Table 'x.sesiones' doesn't exist"))
        s.record(make(text="SELECT * FROM selecciones_especiales"))
        s.record(make(text="SELECT 1 AS uno", environment="production"))
        yield s


def texts(rs):
    return sorted(e.text for e in rs)


def test_insensible_a_mayusculas(store):
    assert len(store.search("select")) == 3
    assert len(store.search("SELECT")) == 3
    assert len(store.search("SeLeCt")) == 3


def test_acentos_en_ambos_sentidos(store):
    assert len(store.search("malaga")) == 1
    assert len(store.search("MÁLAGA")) == 1
    assert len(store.search("ano")) == 1
    assert len(store.search("año")) == 1


def test_sin_prefijo_es_palabra_completa(store):
    assert len(store.search("selec")) == 0
    assert len(store.search("sel")) == 0


def test_prefijo_con_asterisco(store):
    assert len(store.search("selecc*")) == 1
    assert len(store.search("SELEC*")) == 3
    assert len(store.search("sel*")) == 3
    assert len(store.search("zzz*")) == 0


def test_and_implicito(store):
    assert len(store.search("select clientes")) == 1
    assert len(store.search("select pedidos")) == 0


def test_busca_en_error_y_tablas(store):
    assert len(store.search("doesn")) == 1
    assert len(store.search("items")) == 1
    assert len(store.search("db")) == 1
    assert len(store.search("sesiones")) == 1


def test_combina_con_filtros(store):
    assert len(store.search("select", environment="production")) == 1
    assert store.count("select", environment="local") == 2
    assert store.count("select", outcome=HistoryOutcome.FAILED) == 0


def test_consulta_vacia_o_none_sin_fts(store):
    assert len(store.search(None)) == 5
    assert len(store.search("")) == 5
    assert len(store.search("   \t\n")) == 5


def test_consulta_sin_terminos_no_devuelve_nada(store):
    for q in ['"', "*", "---", "()", '""', "- * -", "'"]:
        assert store.search(q) == [], q
        assert store.count(q) == 0, q


HOSTILE = [
    '"',
    '""',
    '"" ""',
    "'",
    "NEAR(a b)",
    "NEAR(",
    "a NEAR b",
    "a AND",
    "AND",
    "OR",
    "NOT",
    "a OR b",
    "a NOT b",
    "-a",
    "- a",
    "a -b",
    "*",
    "a*b*",
    "**",
    "a**",
    "(a",
    "a)",
    "((()))",
    "text:a",
    "error:a OR tables:b",
    "{text error}: a",
    "^a",
    "a^",
    "a + b",
    "a;b",
    "a'; DROP TABLE entries; --",
    '"; DROP TABLE entries; --',
    "\\",
    "\x00",
    "a\x00b",
    "\ud800",
    "ñ" * 500,
    "a " * 500,
    "é*",
    "col:*",
    "entries_fts",
    "MATCH",
    "rank",
    "bm25(entries_fts)",
    "a b c d e f g h i j k l m n o p q r s t u v w x y z a b c d e f g h i j k l m n o p",
    "😀",
    "日本語",
    "؟",
]


@pytest.mark.parametrize("q", HOSTILE)
def test_consultas_hostiles_no_rompen(store, q):
    out = store.search(q)
    assert isinstance(out, list)
    assert store.count(q) == len(store.search(q, limit=1000))
    assert store.count() == 5


def test_operadores_son_terminos_literales(store):
    assert store.search("select OR zzzz") == []
    assert store.search("select NOT clientes") == []
    assert len(store.search("select AND clientes")) == 0
    assert len(store.search("text:select")) == 0


def test_inyeccion_no_altera_la_tabla(store):
    store.search("x'; DROP TABLE entries; --")
    store.search('"; DELETE FROM entries; --')
    assert store.count() == 5


def test_fts_query_forma():
    assert fts_query(None) is None
    assert fts_query("  ") is None
    assert fts_query("a b*") == '"a" "b"*'
    assert fts_query("***") == ""
    assert fts_query('x"y') == '"x" "y"'
    assert fts_query('NEAR(a, b) OR "c"') == '"NEAR" "a" "b" "OR" "c"'
    assert fts_query("foo_bar") == '"foo" "bar"'


def test_limite_de_terminos():
    q = fts_query(" ".join(f"t{i}" for i in range(100)))
    assert q.count('"') == 64


def test_valor_redactado_no_es_buscable(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite", clock=clock) as s:
        s.record(make(text="ALTER USER x IDENTIFIED BY 'CANARYsecreto'"))
        assert s.search("CANARYsecreto") == []
        assert len(s.search("identified")) == 1


def test_indice_se_mantiene_tras_prune_y_clear(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite", max_entries=3, clock=clock) as s:
        for i in range(6):
            s.record(make(ts=f"2026-05-10T00:00:0{i}Z", text=f"alfa{i} comun"))
        s.prune()
        assert s.count("comun") == 3
        assert s.search("alfa0") == [] and len(s.search("alfa5")) == 1
        s.clear()
        assert s.count("comun") == 0
        s._conn().execute("INSERT INTO entries_fts(entries_fts) VALUES ('integrity-check')")
