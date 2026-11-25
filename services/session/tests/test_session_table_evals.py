# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Gate del eval de tablas (Fase 7.3): nombres hostiles por motor y sabotajes que deben fallar.
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "session_run_table_evals", Path(__file__).parents[1] / "evals" / "run_table_evals.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)
ENGINE = MOD.Engine


def _failed(cases):
    return [name for name, ok in cases if not ok]


@pytest.mark.parametrize("engine", [ENGINE.MYSQL, ENGINE.MARIADB, ENGINE.POSTGRESQL])
def test_eval_sql_nombres_hostiles_reparsean_al_nombre_exacto(engine):
    cases = MOD.part_sql(engine)
    assert len(cases) >= 1300 and _failed(cases) == []
    assert sum(1 for n, _ in cases if n.endswith(":select")) >= 300


def test_eval_mongo_nombres_hostiles_reparsean_al_nombre_exacto():
    cases = MOD.part_mongo()
    assert sum(1 for n, _ in cases if n.endswith(":find")) >= 300
    assert _failed(cases) == []


def test_eval_limit_y_offset_acotados():
    assert _failed(MOD.part_limits()) == []


def test_eval_es_determinista():
    a, b = MOD.part_sql(ENGINE.MYSQL, 40), MOD.part_sql(ENGINE.MYSQL, 40)
    assert a == b


def test_sabotaje_sin_duplicar_backticks_falla_el_eval(monkeypatch):
    monkeypatch.setattr(MOD._table, "quote_mysql", lambda n: "`" + n + "`")
    assert _failed(MOD.part_sql(ENGINE.MYSQL, 60))


def test_sabotaje_sin_duplicar_comillas_pg_falla_el_eval(monkeypatch):
    monkeypatch.setattr(MOD._table, "quote_pg", lambda n: '"' + n + '"')
    assert _failed(MOD.part_sql(ENGINE.POSTGRESQL, 60))


def test_sabotaje_sin_escapar_en_mongo_falla_el_eval(monkeypatch):
    monkeypatch.setattr(MOD._table, "quote_mongo", lambda n: '"' + n + '"')
    assert _failed(MOD.part_mongo(60))


def test_sabotaje_sin_validar_where_falla_el_eval(monkeypatch):
    monkeypatch.setattr(MOD._table, "_one_statement", lambda *a, **k: None)
    failed = _failed(MOD.part_sql(ENGINE.POSTGRESQL, 30))
    assert any("where-rechazado" in n for n in failed)


def test_sabotaje_mongo_con_opciones_extra_permitidas_falla_el_eval(monkeypatch):
    monkeypatch.setattr(
        MOD._table, "FIND_KEYS", frozenset({"filter", "sort", "skip", "limit", "hint"})
    )
    assert any("where-rechazado" in n for n in _failed(MOD.part_mongo(80)))


@pytest.mark.parametrize("engine", [ENGINE.MYSQL, ENGINE.MARIADB, ENGINE.POSTGRESQL])
def test_eval_truncate_y_drop_sql_con_riesgo_correcto(engine):
    cases = MOD.part_destructive_sql(engine)
    assert sum(1 for n, _ in cases if n.endswith(":drop_table_sql")) >= 300
    assert _failed(cases) == []


def test_eval_truncate_y_drop_mongo_con_riesgo_correcto():
    cases = MOD.part_destructive_mongo()
    assert sum(1 for n, _ in cases if n.endswith(":truncate_table_sql")) >= 300
    assert _failed(cases) == []


def test_eval_sin_limit():
    assert _failed(MOD.part_no_limit()) == []


def test_sabotaje_truncate_sin_citar_falla_el_eval(monkeypatch):
    monkeypatch.setattr(MOD._table, "quote_mysql", lambda n: "`" + n + "`")
    assert _failed(MOD.part_destructive_sql(ENGINE.MYSQL, 60))


def test_sabotaje_drop_pg_sin_duplicar_comillas_falla_el_eval(monkeypatch):
    monkeypatch.setattr(MOD._table, "quote_pg", lambda n: '"' + n + '"')
    assert _failed(MOD.part_destructive_sql(ENGINE.POSTGRESQL, 60))


def test_sabotaje_mongo_destructivo_sin_escapar_falla_el_eval(monkeypatch):
    monkeypatch.setattr(MOD._table, "quote_mongo", lambda n: '"' + n + '"')
    assert _failed(MOD.part_destructive_mongo(80))


def test_sabotaje_truncate_con_verbo_equivocado_falla_el_eval(monkeypatch):
    real = MOD._table._destructive

    def swapped(engine, table, database, verb, op):
        return real(engine, table, database, "DROP TABLE" if verb == "TRUNCATE TABLE" else verb, op)

    monkeypatch.setattr(MOD._table, "_destructive", swapped)
    assert any("truncate" in n for n in _failed(MOD.part_destructive_sql(ENGINE.MYSQL, 20)))


def test_sabotaje_limit_none_que_deja_limit_falla_el_eval(monkeypatch):
    real = MOD._table._assemble
    monkeypatch.setattr(
        MOD._table, "_assemble", lambda t, w, o, limit, off: real(t, w, o, limit or 5, off)
    )
    assert any("sin-limit" in n for n in _failed(MOD.part_no_limit()))
