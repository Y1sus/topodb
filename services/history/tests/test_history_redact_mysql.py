# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Batería de redacción para sentencias MySQL/MariaDB: ninguna credencial sobrevive.
import pytest
from tdb_history import redact_statement

SECRETS = [
    "CANARY1",
    "pa ss CANARY2",
    "x''y CANARY3",
    "x\\'y CANARY4",
    "a;b CANARY5",
    "ünï CANARY6 ñ",
    "--c CANARY7",
    "/*x*/ CANARY8",
    "#h CANARY9",
]

TEMPLATES = [
    "CREATE USER 'app'@'%' IDENTIFIED BY '{S}'",
    "CREATE USER IF NOT EXISTS 'app'@'localhost' IDENTIFIED BY '{S}' PASSWORD EXPIRE",
    "ALTER USER 'app'@'%' IDENTIFIED BY '{S}'",
    "ALTER USER 'app'@'%' IDENTIFIED BY '{S}' REPLACE '{S}'",
    "ALTER USER USER() IDENTIFIED BY '{S}'",
    "CREATE USER x IDENTIFIED WITH mysql_native_password BY '{S}'",
    "CREATE USER x IDENTIFIED WITH caching_sha2_password AS '{S}'",
    "CREATE USER x IDENTIFIED WITH sha256_password BY '{S}' AND IDENTIFIED WITH ldap AS '{S}'",
    "CREATE USER x IDENTIFIED VIA mysql_native_password USING PASSWORD('{S}')",
    "CREATE USER x IDENTIFIED VIA ed25519 USING '{S}'",
    "GRANT ALL ON db.* TO 'x'@'%' IDENTIFIED BY '{S}'",
    "GRANT SELECT ON *.* TO x IDENTIFIED BY PASSWORD '{S}'",
    "SET PASSWORD = '{S}'",
    "SET PASSWORD = PASSWORD('{S}')",
    "SET PASSWORD FOR 'x'@'%' = '{S}'",
    "SET PASSWORD FOR x = PASSWORD('{S}')",
    "SET PASSWORD FOR x = OLD_PASSWORD('{S}')",
    "SET @pwd = '{S}'",
    "SET @password:='{S}'",
    "SELECT PASSWORD('{S}')",
    "SELECT * FROM users WHERE password = '{S}'",
    "SELECT * FROM users WHERE login='bob' AND password=MD5('{S}')",
    "UPDATE users SET password = '{S}' WHERE id = 1",
    "UPDATE users SET name='x', passwd=SHA2('{S}', 256) WHERE id=1",
    "INSERT INTO users (name, password) VALUES ('bob', '{S}')",
    "INSERT INTO users(id,name,email,role,created,password,x) VALUES (1,'a','b','c','d','{S}','e')",
    "INSERT INTO t (api_key) VALUES ('{S}')",
    "INSERT INTO cfg(k,v) VALUES ('token','{S}')",
    "INSERT INTO cfg(k,v) VALUES ('db_secret','{S}')",
    "UPDATE cfg SET secret='{S}' WHERE k=1",
    "CHANGE MASTER TO MASTER_HOST='h', MASTER_USER='r', MASTER_PASSWORD='{S}'",
    "CHANGE REPLICATION SOURCE TO SOURCE_PASSWORD='{S}'",
    "START SLAVE USER='u' PASSWORD='{S}'",
    "START REPLICA USER='u' PASSWORD='{S}'",
    "CREATE SERVER s FOREIGN DATA WRAPPER mysql OPTIONS (USER 'u', PASSWORD '{S}', HOST 'h')",
    "CREATE USER x IDENTIFIED BY '{S}' REQUIRE SSL",
    "/*!50000 CREATE USER x IDENTIFIED BY '{S}' */",
    "/*M!100000 SET PASSWORD='{S}' */",
    "ALTER USER x IDENTIFIED BY '{S}' -- fin",
    "ALTER USER x # comentario\n IDENTIFIED BY '{S}'",
    "ALTER USER x IDENTIFIED /* c */ BY /* d */ '{S}'",
    "ALTER USER x IDENTIFIED\n  BY\n  '{S}'",
    "SELECT AES_ENCRYPT('data', '{S}')",
    "SELECT AES_DECRYPT(col, '{S}') FROM t",
    "SELECT * FROM t WHERE access_token = '{S}'",
    'SELECT * FROM t WHERE bearer = "{S}"',
    'SET PASSWORD = "{S}"',
    'ALTER USER x IDENTIFIED BY "{S}"',
    "SET GLOBAL validate_password.policy=LOW; ALTER USER x IDENTIFIED BY '{S}'",
    "CREATE USER a IDENTIFIED BY '{S}', b IDENTIFIED BY '{S}'",
    "SELECT 1; ALTER USER x IDENTIFIED BY '{S}'; SELECT 2",
    "UPDATE t SET d=JSON_SET(d, '$.password', '{S}') WHERE id=1",
    'INSERT INTO cfg VALUES (\'{{"password": "{S}"}}\')',
]


def _case(template: str, how: str, secret: str) -> str:
    parts = template.split("{S}")
    fn = {"upper": str.upper, "lower": str.lower, "mixed": str.swapcase}[how]
    return secret.join(fn(p) for p in parts)


def test_hay_al_menos_cuarenta_plantillas():
    assert len(TEMPLATES) >= 40


@pytest.mark.parametrize("secret", SECRETS)
@pytest.mark.parametrize("how", ["upper", "lower", "mixed"])
@pytest.mark.parametrize("template", TEMPLATES)
def test_mysql_no_sobrevive_credencial(template, how, secret):
    sql = _case(template, how, secret)
    out, redacted = redact_statement(sql)
    assert "CANARY" not in out, out
    assert redacted
    assert "'***'" in out


def test_mysql_conserva_estructura():
    out, _ = redact_statement("CREATE USER 'app'@'%' IDENTIFIED BY 'hunter22'")
    assert out == "CREATE USER 'app'@'%' IDENTIFIED BY '***'"


def test_mysql_multilinea_preserva_otras_lineas():
    sql = "SELECT 1;\nALTER USER x\n  IDENTIFIED BY 'CANARY1';\nSELECT 2;"
    out, redacted = redact_statement(sql)
    assert out == "SELECT 1;\nALTER USER x\n  IDENTIFIED BY '***';\nSELECT 2;"
    assert redacted
