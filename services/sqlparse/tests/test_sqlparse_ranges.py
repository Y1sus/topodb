# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: invariante text == sql[start:end] y rangos ordenados sobre muchos scripts.
# ruff: noqa: E501, S311
import random

import pytest
from sqlparse_helpers import ALL, parse

FRAGMENTS = [
    "SELECT 1", "DELETE FROM t", "UPDATE t SET a = 1 WHERE b = 2", "DROP TABLE x", "'a;b'",
    "\"q;\"", "-- c;\n", "/* ; */", ";", ";;", " ", "\n", "\t", "/*!50000 SELECT 1 */", "'it''s'",
    "$$ x; $$", "DELIMITER $$\n", "`a;b`", "# c\n", "'a\\'", "(", ")", "'", "\"", "/*", "*/",
    "\x00", "ñ", "😀", "INSERT INTO t VALUES (1)", "WITH d AS (DELETE FROM t RETURNING *) SELECT 1",
]  # fmt: skip


def _script(rng: random.Random) -> str:
    return "".join(rng.choice(FRAGMENTS) for _ in range(rng.randint(1, 14)))


@pytest.mark.parametrize("engine", ALL)
def test_invariante_de_rangos_en_scripts_aleatorios(engine):
    rng = random.Random(7)
    for _ in range(250):
        sql = _script(rng)
        prev_end = 0
        for s in parse(sql, engine):
            assert s.text == sql[s.start : s.end]
            assert s.text.strip(" \t\r\n\f\v")
            assert prev_end <= s.start < s.end <= len(sql)
            assert s.end is not None
            prev_end = s.end


def test_riesgos_unicos_y_en_orden_de_declaracion():
    from tdb_contracts import Risk

    rng = random.Random(11)
    order = list(Risk)
    for _ in range(200):
        for s in parse(_script(rng)):
            assert list(s.risks) == [r for r in order if r in s.risks]
            assert len(set(s.tables)) == len(s.tables)
            assert list(s.tables) == sorted(s.tables)
            assert all(t and "\x00" not in t for t in s.tables)


def test_ida_y_vuelta_del_contrato_sin_saltos_de_linea():
    from tdb_contracts import Statement

    sql = "DELETE FROM db.t WHERE a = 1; DROP TABLE x; SELECT * FROM t"
    for s in parse(sql):
        assert Statement.from_dict(s.to_dict()) == s
