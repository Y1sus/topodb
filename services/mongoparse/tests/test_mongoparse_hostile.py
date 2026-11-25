# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# ruff: noqa: S311
# Pruebas de puerta de mongoparse: profundidad, tamaño, basura y entradas mutadas (nunca lanzan).
import random
import sys

import pytest
from tdb_contracts import Risk, Statement
from tdb_mongoparse import parse_script

BS = chr(92)


def check(text: str) -> tuple[Statement, ...]:
    out = parse_script(text)
    prev = 0
    for s in out:
        assert s.end is not None
        assert prev <= s.start < s.end <= len(text)
        assert s.text == text[s.start : s.end]
        assert s.risks == tuple(r for r in Risk if r in s.risks)
        prev = s.end
    return out


@pytest.mark.parametrize(
    "text",
    [
        "db.a.find(" + "{a:" * 50000 + "1" + "}" * 50000 + ")",
        "db.a.find(" + "[" * 100000 + "]" * 100000 + ")",
        "db.a.find(" + "(" * 100000,
        "db.a.find({a: " + "[" * 5000 + "1" + "]" * 5000 + "})",
        "db.a.find(" + "{$and: [" * 3000 + "{}" + "]}" * 3000 + ")",
    ],
)
def test_profundidad_enorme_es_unclassified(text):
    out = check(text)
    assert out
    assert all(Risk.UNCLASSIFIED in s.risks for s in out)


def test_profundidad_dentro_del_limite_se_clasifica():
    (s,) = check("db.a.find({a: " + "[" * 30 + "1" + "]" * 30 + "})")
    assert Risk.UNCLASSIFIED not in s.risks


def test_recursion_error_se_convierte_en_unclassified(monkeypatch):
    import tdb_mongoparse._script as script

    def boom(_text):
        raise RecursionError

    monkeypatch.setattr(script, "classify", boom)
    (s,) = parse_script("db.a.deleteMany({})")
    assert {Risk.UNCLASSIFIED, Risk.DELETE_WITHOUT_WHERE, Risk.WRITE} <= set(s.risks)
    assert s.text == "db.a.deleteMany({})"


def test_cualquier_excepcion_inesperada_falla_cerrado(monkeypatch):
    import tdb_mongoparse._script as script

    monkeypatch.setattr(script, "classify", lambda _t: 1 / 0)
    (s,) = parse_script("db.a.drop()")
    assert {Risk.UNCLASSIFIED, Risk.DROP, Risk.DDL, Risk.WRITE} <= set(s.risks)


def test_tamano_y_basura():
    assert len(check("db.a.insertOne({a: '" + "x" * 300_000 + "'})")) == 1
    assert len(check(";".join(["db.a.find({a: 1})"] * 5000))) == 5000
    assert len(check("db" + ".a" * 50000 + ".find()")) == 1
    assert check("db.a.find()" + ".limit(1)" * 20000)
    assert check("db.a.find({a: '\x00'})\x00")
    assert check("db.a.find({a: '\ud800'}); db.b.drop()")
    assert check("db.a.find({a: '" + BS * 1000)
    assert check("db.a.drop() /* " + "*" * 1000)
    assert check("\x00\x01\x02  ﻿​")
    assert check("db.a.find()" + "\n" * 100000 + ".limit(1)")


def test_la_recursion_de_python_no_se_agota_con_el_limite_por_defecto():
    assert sys.getrecursionlimit() >= 1000
    check("db.a.find(" + "{a:" * 900 + "1" + "}" * 900 + ")")


def test_mutaciones_aleatorias_nunca_lanzan():
    rng = random.Random(1234)
    seeds = [
        "db.users.find({a: 1}).sort({a: 1}).limit(5)",
        'db["users"]["deleteMany"]({ /* c */ })',
        "db.getSiblingDB('o').x.aggregate([{$out: 'y'}]); show dbs",
        "db.runCommand({find: 'x', filter: {}})",
        "db.u.bulkWrite([{updateMany: {filter: {}, update: {$set: {a: 1}}}}])",
    ]
    alphabet = list("{}[]()'\"`;,.:/*\\\n $a1") + [
        "//",
        "/*",
        "*/",
        "db.",
        "drop()",
        "=>",
        "\x00",
        " ",
    ]
    for _ in range(1500):
        text = rng.choice(seeds)
        for _ in range(rng.randint(1, 4)):
            i = rng.randrange(len(text) + 1)
            op = rng.randrange(4)
            if op == 0:
                text = text[:i] + rng.choice(alphabet) + text[i:]
            elif op == 1:
                text = text[:i] + text[i + 1 :]
            elif op == 2:
                text = text[:i]
            else:
                text = text[:i] + rng.choice(alphabet) + text[i + 1 :]
        check(text)


def test_cualquier_cadena_aleatoria_nunca_lanza():
    rng = random.Random(99)
    alphabet = "db.a{}[]()'\"`;,:/*\\\n \t$-+=<>!?0123456789xyzé "
    for _ in range(1500):
        check("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60))))
