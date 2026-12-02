# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Redacción de credenciales en SQL que viaja dentro de un literal (PREPARE, SET, EXECUTE).
# ruff: noqa: S608
import time

import pytest
from tdb_history import redact_statement
from tdb_history.redact import redact_error, redact_text

KEY = "ClaveFalsa1"


def q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


USER = "ALTER USER u IDENTIFIED BY " + q(KEY)

EXACT = [
    ("SET @s = " + q("CREATE USER u IDENTIFIED BY " + q(KEY)), "SET @s = '***'"),
    (r"PREPARE st FROM 'ALTER USER u IDENTIFIED BY \'ClaveFalsa1\''", "PREPARE st FROM '***'"),
    ("PREPARE st FROM " + q(USER), "PREPARE st FROM '***'"),
    (r"EXECUTE E'ALTER ROLE u IDENTIFIED BY \'ClaveFalsa1\''", "EXECUTE E'***'"),
    ("PREPARE st FROM \"ALTER USER u IDENTIFIED BY 'ClaveFalsa1'\"", "PREPARE st FROM '***'"),
    (r'PREPARE st FROM "ALTER USER u IDENTIFIED BY \"ClaveFalsa1\""', "PREPARE st FROM '***'"),
    ("PREPARE st FROM 'ALTER USER u IDENTIFIED BY \"ClaveFalsa1\"'", "PREPARE st FROM '***'"),
    ("SET @s = " + q("PREPARE st FROM " + q(USER)), "SET @s = '***'"),
    ("DO $$ ALTER USER u IDENTIFIED BY 'ClaveFalsa1' $$", "DO '***'"),
    ("SELECT 1 /* PREPARE st FROM " + q(USER) + " */", "SELECT 1 /* PREPARE st FROM '***' */"),
    ("SET @s = " + q("SELECT crypt(" + q(KEY) + ", 'x')"), "SET @s = '***'"),
]


@pytest.mark.parametrize(("sql", "want"), EXACT)
def test_literal_anidado_se_tapa_entero(sql, want):
    assert redact_statement(sql) == (want, True)
    assert redact_statement(want) == (want, False)


@pytest.mark.parametrize(("sql", "want"), EXACT)
def test_error_que_repite_solo_la_clave(sql, want):
    secrets = redact_text(sql)[1]
    out, changed = redact_error(f"rechazado cerca de {KEY} en la linea 1", secrets)
    assert out == "rechazado cerca de *** en la linea 1" and changed


@pytest.mark.parametrize("key", [r"Clave\Falsa1", "Clave''Falsa1"])
def test_error_con_clave_con_barra_o_comilla_en_postgres(key):
    sql = "EXECUTE " + q(f"ALTER ROLE u IDENTIFIED BY '{key}'")
    err = "rechazado: " + key.replace("''", "'")
    out, _ = redact_error(err, redact_text(sql)[1])
    assert "Falsa1" not in (out or ""), out


@pytest.mark.parametrize("levels", [3, 4, 8])
@pytest.mark.parametrize("word", ["identified", "crypt", "token"])
def test_profundidad_agotada_falla_cerrado(levels, word):
    sql = word
    for _ in range(levels):
        sql = "SELECT " + q(sql)
    assert redact_statement(sql) == ("SELECT '***'", True)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'identified'",
        "SELECT 'IDENTIFIED BY'",
        "SELECT * FROM t WHERE f = 'crypt'",
        'SELECT "identified" FROM t',
        "SELECT 'SELECT password'",
        "SELECT 'users identified yesterday'",
        "SET @s = " + q("SELECT 'identified'"),
        "SET @s = " + q("SELECT * FROM t WHERE x = 'abc' -- crypt"),
        "SELECT $$SELECT token$$",
    ],
)
def test_literal_con_disparador_sin_secreto_no_cambia(sql):
    assert redact_statement(sql) == (sql, False)


def test_clave_en_variable_aparte_es_un_limite_conocido():
    sql = "SET @p = 'ClaveFalsa1'; SET @s = CONCAT('ALTER USER u IDENTIFIED BY ', QUOTE(@p))"
    assert KEY in redact_statement(sql)[0]


def test_anidado_sin_costo_exponencial():
    deep = "identified " + "\\'x\\' " * 20_000
    for _ in range(2):
        deep = "SELECT " + q(deep)
    t0 = time.perf_counter()
    redact_statement(deep)
    redact_statement("SELECT " + ", ".join([q("crypt \\ 'a' " * 20)] * 2_000))
    redact_statement("SELECT " + ", ".join(q(f"identified {i} \\n 'a'") for i in range(5_000)))
    redact_statement("/* /* SELECT " + q(q("crypt " * 20_000)) + " */")
    assert time.perf_counter() - t0 < 2.0
