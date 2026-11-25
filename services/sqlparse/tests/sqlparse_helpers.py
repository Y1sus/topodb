# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Utilidades compartidas por las pruebas de sqlparse.
from tdb_contracts import Engine, Risk, Statement, StatementKind
from tdb_sqlparse import parse_script

MYSQL, MARIADB, PG = Engine.MYSQL, Engine.MARIADB, Engine.POSTGRESQL
MY = (MYSQL, MARIADB)
ALL = (MYSQL, MARIADB, PG)
R = Risk
K = StatementKind


def parse(sql: str, engine: Engine = MYSQL) -> tuple[Statement, ...]:
    return parse_script(sql, engine)


def one(sql: str, engine: Engine = MYSQL) -> Statement:
    stmts = parse_script(sql, engine)
    assert len(stmts) == 1, [s.text for s in stmts]
    return stmts[0]


def risks(sql: str, engine: Engine = MYSQL) -> frozenset[Risk]:
    return frozenset(one(sql, engine).risks)


def texts(sql: str, engine: Engine = MYSQL) -> list[str]:
    return [s.text for s in parse_script(sql, engine)]
