# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval sin red de filter_condition: ida y vuelta de literales hostiles y filtro previo aleatorio.
from __future__ import annotations

import random
import re
import sys

from tdb_contracts import Engine, Statement, StatementKind
from tdb_driver import parse_mongo_plan
from tdb_session import FilterRejected
from tdb_session._filter import filter_condition
from tdb_session._plan import parse_script
from tdb_session._table import select_table_sql

SEED = 20261126
CASES = 4000
CHARS = [chr(i) for i in range(160)] + [*"'\\;-*/$`\"ñ", "\u2028", "\u200b", "\U0001f389"] * 12
ATOMS = [*"a1=()[]'\"`\\-/*#;$eE.x{} \n\r", "''", " OR ", "--", "/*", "é"]
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\"}
PG_TOKEN = re.compile(r"\\u([0-9a-f]{4})|\\U([0-9a-f]{8})|\\(.)|''", re.DOTALL)


def _pg_token(m: re.Match[str]) -> str:
    code = m[1] or m[2]
    if code:
        return chr(int(code, 16))
    return ESCAPES[m[3]] if m[3] else "'"


def decode(engine: Engine, literal: str) -> str:
    """Lo que el servidor leería, sin depender de cómo se generó el literal."""
    if literal.startswith("_utf8mb4 X'"):
        return bytes.fromhex(literal[11:-1]).decode("utf-8")
    if engine is Engine.POSTGRESQL and literal.startswith("E'"):
        return PG_TOKEN.sub(_pg_token, literal[2:-1])
    body = literal[1:-1]
    if "\\" in body or "'" in body.replace("''", ""):
        raise ValueError("literal dependiente de la configuración")
    return body.replace("''", "'")


def one_statement(engine: Engine, where: str) -> tuple[str, Statement]:
    text = select_table_sql(engine, "t", where=where)
    (st,) = parse_script(text, engine)
    if st.text != text:
        raise ValueError("no es una sola sentencia")
    return text, st


def value_case(engine: Engine, value: str) -> None:
    try:
        where = filter_condition(engine, "c", [value])
    except FilterRejected:
        nul = engine is Engine.POSTGRESQL and "\x00" in value
        if nul or value.startswith(("0x", "{", "[")):
            return
        raise
    text, st = one_statement(engine, where)
    if st.kind is not StatementKind.SELECT or st.risks:
        raise ValueError("el literal cambia la clasificación de la lectura")
    if engine is Engine.MONGODB:
        got = parse_mongo_plan(text).args["filter"]["c"]["$in"][-1]
    else:
        got = decode(engine, where.split(" = ", 1)[1])
    if got != value:
        raise ValueError("el literal no conserva el valor")


def base_case(engine: Engine, base: str) -> None:
    try:
        where = filter_condition(engine, "c", [1], base=base)
    except FilterRejected:
        return
    one_statement(engine, where)
    if base.strip() and engine is not Engine.MONGODB:
        quote = '"' if engine is Engine.POSTGRESQL else "`"
        if where != f"({base.strip()}) AND {quote}c{quote} = 1":
            raise ValueError("el filtro previo no quedó encerrado")


def main() -> int:
    rng = random.Random(SEED)
    failed = 0
    for engine in Engine:
        bad = 0
        for _ in range(CASES):
            value = "".join(rng.choice(CHARS) for _ in range(rng.randint(0, 14)))
            base = "".join(rng.choice(ATOMS) for _ in range(rng.randint(1, 10)))
            for check, arg in ((value_case, value), (base_case, base)):
                try:
                    check(engine, arg)
                except Exception as exc:  # noqa: BLE001
                    bad += 1
                    if bad <= 5:
                        print(f"  {engine.value} {check.__name__} {arg!r}: {exc}")
        print(f"{engine.value}: {2 * CASES - bad}/{2 * CASES}")
        failed += bad
    print("OK" if not failed else f"FALLOS: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
