# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Redacción general: URLs, palabras sensibles, comentarios, errores, idempotencia y casos benignos.
import time

import pytest
from tdb_history import redact_statement
from tdb_history.redact import redact_error, redact_text

URLS = [
    "postgres://app:CANARY1@db.example.test:5432/main",
    "mysql://root:CANARY1@127.0.0.1/db?ssl=true",
    "postgresql://u:CANARY1@h/db",
    "mongodb://admin:CANARY1@h1:27017,h2:27017/?replicaSet=rs",
    "redis://:CANARY1@cache:6379/0",
    "https://user:CANARY1@host.example.test/path",
    "ssh://git:p@CANARY1@host/repo",
    "postgres://u:pa%2Fss-CANARY1@h/db",
]


@pytest.mark.parametrize("url", URLS)
@pytest.mark.parametrize("wrap", ["{U}", "'{U}'", "SELECT '{U}'", "-- {U}", "/* {U} */", '"{U}"'])
def test_url_con_clave(url, wrap):
    out, red = redact_statement(wrap.replace("{U}", url))
    assert "CANARY" not in out, out
    assert red


def test_url_sin_clave_no_cambia():
    sql = "SELECT 'postgres://user@host/db'"
    assert redact_statement(sql) == (sql, False)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "SELECT * FROM users WHERE id = 'abc' AND name = 'bob'",
        "INSERT INTO t (a, b) VALUES ('x', 'y')",
        "UPDATE t SET a = 'x' WHERE b = 'y'",
        "DELETE FROM t WHERE id IN ('a', 'b')",
        "SELECT 'it''s' AS x, \"col\" FROM `t`",
        "SELECT $$hola$$",
        "SELECT * FROM information_schema.columns WHERE column_name = 'password'",
        "SELECT password FROM users",
        "CREATE TABLE t (password VARCHAR(255), token TEXT)",
        "SELECT 'a;b', 'c--d' -- nota",
        "SHOW TABLES",
        "SELECT 'ñandú', 'héllo'",
        "EXPLAIN SELECT * FROM t WHERE x = 'abc'",
        "SELECT col FROM t WHERE y = 'password_hash'",
    ],
)
def test_benigno_no_cambia(sql):
    assert redact_statement(sql) == (sql, False)


def test_idempotente():
    sql = "ALTER USER x IDENTIFIED BY 'CANARY1'; SELECT 'postgres://u:CANARY2@h/d'"
    once, red1 = redact_statement(sql)
    twice, red2 = redact_statement(once)
    assert red1 and not red2
    assert once == twice


def test_comentario_con_secreto():
    out, red = redact_statement("-- password: CANARY1\nSELECT 1")
    assert "CANARY" not in out and red
    out, red = redact_statement("/* token = 'CANARY2' */ SELECT 1")
    assert "CANARY" not in out and red


def test_valor_sin_comillas_en_comentario():
    out, _ = redact_statement("SELECT 1 # pwd=CANARY1")
    assert "CANARY" not in out


def test_literal_con_palabra_sensible_y_valor():
    out, red = redact_statement("INSERT INTO n VALUES ('mi password es CANARY1')")
    assert "CANARY" not in out and red


def test_cadena_sin_cerrar_se_enmascara_hasta_el_final():
    out, red = redact_statement("ALTER USER x IDENTIFIED BY 'CANARY1 y mas texto")
    assert "CANARY" not in out and red


def test_dolar_sin_cerrar():
    out, _ = redact_statement("ALTER USER x PASSWORD $$CANARY1")
    assert "CANARY" not in out


def test_ventana_de_40_caracteres():
    near = "SELECT token, " + "a" * 5 + " FROM t WHERE x = 'CANARY1'"
    far = "SELECT token FROM " + "t" * 60 + " WHERE x = 'visible'"
    assert "CANARY" not in redact_statement(near)[0]
    assert "visible" in redact_statement(far)[0]


def test_punto_y_coma_reinicia_ventana():
    out, _ = redact_statement("SELECT token; SELECT 'visible'")
    assert "visible" in out


def test_unicode_y_mayusculas_de_ancho_completo():
    out, _ = redact_statement("ＳＥＴ ＰＡＳＳＷＯＲＤ = 'CANARY1'")
    assert "CANARY" not in out


def test_texto_vacio_y_raro():
    assert redact_statement("") == ("", False)
    assert redact_statement("\ud800 password '")[0]
    assert redact_statement("'" * 5000)[1] is False


def test_sin_backtracking_catastrofico():
    t0 = time.perf_counter()
    redact_statement("PASSWORD '" + "\\" * 200_000)
    redact_statement("PASSWORD '" + "a''" * 100_000)
    redact_statement("/*" * 100_000 + "password 'x'")
    redact_statement("INSERT INTO f(token,data) VALUES ('x', X'" + "ab" * 100_000 + "')")
    redact_error("password " + "a" * 50_000, [])
    redact_statement("-- token " + "a" * 50_000)
    redact_statement("x://:" * 20_000)
    redact_statement("'" + "password" * 20_000 + "'")
    redact_error("password" * 20_000, [])
    redact_error("password" + " " * 100_000 + "x", [])
    values = ",".join(f"('a{i}')" for i in range(10_000))
    redact_statement("INSERT INTO t(password) VALUES " + values)  # noqa: S608
    assert time.perf_counter() - t0 < 2.0


def test_identified_con_plugin_de_nombre_largo():
    plugin = "un_plugin_de_autenticacion_con_nombre_muy_largo_xyz"
    sql = f"CREATE USER x IDENTIFIED WITH {plugin} BY 'CANARY1'"
    out, red = redact_statement(sql)
    assert "CANARY" not in out and red
    sql = f"ALTER USER x IDENTIFIED WITH {plugin} AS 'CANARY2'"
    assert "CANARY" not in redact_statement(sql)[0]


def test_hex_blob_largo_con_columna_sensible_es_rapido_y_enmascarado():
    out, red = redact_statement(
        "INSERT INTO f(token, d) VALUES ('CANARY1', X'" + "ab" * 50_000 + "')"
    )
    assert "CANARY" not in out and red


def test_error_eco_de_sentencia_se_limpia():
    secrets = redact_text("ALTER USER x IDENTIFIED BY 'CANARY-secreto1'")[1]
    err = "You have an error in your SQL syntax near 'IDENTIFIED BY 'CANARY-secreto1'' at line 1"
    out, changed = redact_error(err, secrets)
    assert "CANARY" not in (out or "") and changed


def test_error_con_clave_valor():
    out, changed = redact_error("fallo: password=CANARY1 host=h", [])
    assert "CANARY" not in (out or "") and changed
    out, _ = redact_error("fallo de pwd: CANARY2", [])
    assert "CANARY" not in (out or "")


def test_error_none_o_vacio():
    assert redact_error(None, []) == (None, False)
    assert redact_error("", []) == ("", False)


def test_error_benigno_no_cambia():
    msg = "Table 'db.t' doesn't exist"
    assert redact_error(msg, []) == (msg, False)
