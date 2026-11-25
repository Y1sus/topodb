# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Batería de redacción para sentencias PostgreSQL: ninguna credencial sobrevive.
import pytest
from tdb_history import redact_statement

SECRETS = [
    "CANARY1",
    "pa ss CANARY2",
    "x''y CANARY3",
    "a;b CANARY5",
    "ünï CANARY6 ñ",
    "--c CANARY7",
    "/*x*/ CANARY8",
    "p@ss CANARY9",
]

TEMPLATES = [
    "CREATE ROLE app LOGIN PASSWORD '{S}'",
    "CREATE USER app WITH PASSWORD '{S}'",
    "CREATE USER app WITH ENCRYPTED PASSWORD '{S}'",
    "CREATE USER app WITH LOGIN SUPERUSER PASSWORD '{S}' VALID UNTIL 'infinity'",
    "ALTER ROLE app PASSWORD '{S}'",
    "ALTER USER app WITH PASSWORD '{S}'",
    "ALTER USER app WITH ENCRYPTED PASSWORD '{S}'",
    "ALTER ROLE app SET password_encryption = 'scram-sha-256'; ALTER ROLE app PASSWORD '{S}'",
    "CREATE ROLE app PASSWORD $${S}$$",
    "ALTER USER app PASSWORD $pw${S}$pw$",
    "ALTER USER app PASSWORD E'{S}'",
    "ALTER USER app PASSWORD U&'{S}'",
    "CREATE USER app PASSWORD '{S}' IN ROLE r",
    "CREATE SERVER s FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host 'h', password '{S}')",
    "CREATE USER MAPPING FOR app SERVER s OPTIONS (user 'u', password '{S}')",
    "ALTER USER MAPPING FOR app SERVER s OPTIONS (SET password '{S}')",
    "ALTER SERVER s OPTIONS (ADD password '{S}')",
    "SELECT dblink_connect('host=h user=u password={S}')",
    "SELECT dblink('dbname=d user=u password={S}', 'SELECT 1')",
    "CREATE SUBSCRIPTION s CONNECTION 'host=h password={S}' PUBLICATION p",
    "ALTER SUBSCRIPTION s CONNECTION 'host=h password={S}'",
    "SELECT crypt('{S}', gen_salt('bf'))",
    "SELECT pgp_sym_encrypt('data', '{S}')",
    "SELECT pgp_sym_decrypt(col, '{S}')",
    "UPDATE users SET password = crypt('{S}', gen_salt('md5')) WHERE id = 1",
    "INSERT INTO users (name, password) VALUES ('bob', '{S}') RETURNING id",
    "INSERT INTO users (name, password) VALUES ('bob', crypt('{S}', gen_salt('bf')))",
    "SELECT * FROM users WHERE password = '{S}'",
    "SELECT * FROM users WHERE passwd = '{S}' AND active",
    "SELECT set_config('app.token', '{S}', false)",
    "SET app.secret = '{S}'",
    "SET LOCAL app.api_key TO '{S}'",
    "ALTER SYSTEM SET ssl_passphrase_command = '{S}'",
    "COPY t FROM PROGRAM 'curl -H \"Authorization: Bearer {S}\" http://x'",
    "DO $$ BEGIN ALTER USER app PASSWORD '{S}'; END $$",
    "CREATE FUNCTION f() RETURNS text AS $body$ SELECT 'password={S}' $body$ LANGUAGE sql",
    "ALTER USER app WITH PASSWORD '{S}' -- comentario",
    "ALTER USER app WITH PASSWORD /* c */ '{S}'",
    "ALTER USER app WITH\n PASSWORD\n '{S}'",
    "ALTER USER \"app\" WITH PASSWORD '{S}'",
    "ALTER ROLE ALL SET password_encryption='x'; CREATE ROLE a PASSWORD '{S}'; SELECT 1",
    "CREATE ROLE app WITH PASSWORD '{S}' CONNECTION LIMIT 5",
    "ALTER USER app PASSWORD NULL; ALTER USER b PASSWORD '{S}'",
    "SELECT * FROM t WHERE \"password\" = '{S}'",
    "SELECT * FROM t WHERE \"api_key\" = '{S}'",
    "SELECT * FROM t WHERE credential = $${S}$$",
    "SELECT format('ALTER ROLE %I PASSWORD %L', 'app', '{S}')",
    "SELECT '{S}' = password FROM t",
    "SELECT jsonb_build_object('secret', '{S}')",
]


def _case(template: str, how: str, secret: str) -> str:
    parts = template.split("{S}")
    fn = {"upper": str.upper, "lower": str.lower, "mixed": str.swapcase}[how]
    return secret.join(fn(p) for p in parts)


def _skip_unusable(template: str, secret: str) -> bool:
    return "$$" in template and "$$" in secret


def test_hay_al_menos_cuarenta_plantillas():
    assert len(TEMPLATES) >= 40


@pytest.mark.parametrize("secret", SECRETS)
@pytest.mark.parametrize("how", ["upper", "lower", "mixed"])
@pytest.mark.parametrize("template", TEMPLATES)
def test_pg_no_sobrevive_credencial(template, how, secret):
    sql = _case(template, how, secret)
    out, redacted = redact_statement(sql)
    assert "CANARY" not in out, out
    assert redacted


def test_pg_conserva_estructura():
    out, _ = redact_statement("CREATE ROLE app LOGIN PASSWORD 'hunter22'")
    assert out == "CREATE ROLE app LOGIN PASSWORD '***'"


def test_pg_dolar_quoted_se_enmascara_completo():
    out, red = redact_statement('ALTER USER a PASSWORD $x$ho\'la "CANARY" $x$; SELECT 1')
    assert "CANARY" not in out and red
    assert out.endswith("; SELECT 1")


def test_pg_cadena_E_con_escape():
    out, _ = redact_statement("ALTER USER a PASSWORD E'ab\\'CANARY1'")
    assert "CANARY" not in out
