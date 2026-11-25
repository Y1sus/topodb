# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Criterio de salida de Fase 1: config, secrets, tunnel y driver hacen SELECT por túnel real.
import pytest

pytest.importorskip("tdb_driver")
from keyring.backend import KeyringBackend  # noqa: E402
from tdb_config import load  # noqa: E402
from tdb_contracts import SecretRef, Statement  # noqa: E402
from tdb_driver import open_driver  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_tunnel import make_tunnel  # noqa: E402

pytestmark = pytest.mark.eval


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self._data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self._data.get((service, username))

    def set_password(self, service, username, password):
        self._data[(service, username)] = password

    def delete_password(self, service, username):
        self._data.pop((service, username), None)


def _toml(env, sql) -> str:
    bastion = f"""
[connections.tunnel]
kind = "ssh"

[connections.tunnel.ssh]
host = "{env.host}"
port = {env.bastion_port}
user = "tunnel"
"""
    return f"""
schema_version = 3

[[environments]]
name = "local"
color = "#00aa00"
policy = "open"

[[connections]]
id = "e2e-mysql"
name = "E2E MySQL"
engine = "mysql"
host = "mysql"
port = 3306
user = "tdb_test"
environment = "local"
database = "{sql.database}"
secret_ref = "tdb/e2e-mysql"
{bastion}identity_file = "{env.key_plain}"

[[connections]]
id = "e2e-postgres"
name = "E2E PostgreSQL (llave cifrada)"
engine = "postgresql"
host = "postgres"
port = 5432
user = "tdb_test"
environment = "local"
database = "{sql.database}"
secret_ref = "tdb/e2e-postgres"
{bastion}identity_file = "{env.key_enc}"

[[connections]]
id = "e2e-mariadb"
name = "E2E MariaDB (SOCKS5)"
engine = "mariadb"
host = "mariadb"
port = 3306
user = "tdb_test"
environment = "local"
database = "{sql.database}"
secret_ref = "tdb/e2e-mariadb"

[connections.tunnel]
kind = "proxy"

[connections.tunnel.proxy]
host = "{env.host}"
port = {env.socks_port}
"""


QUERIES = {
    "e2e-mysql": ("SELECT 40 + 2 AS respuesta, 'tdb' AS nombre, VERSION() LIKE '8.0%' AS ok", 1),
    "e2e-postgres": ("SELECT 40 + 2 AS respuesta, 'tdb'::text AS nombre, true AS ok", True),
    "e2e-mariadb": ("SELECT 40 + 2 AS respuesta, 'tdb' AS nombre, VERSION() LIKE '11.%' AS ok", 1),
}


def test_phase1_exit_criterion(eval_env, sql, tmp_path, record):
    path = tmp_path / "connections.toml"
    path.write_text(_toml(eval_env, sql), encoding="utf-8")
    config = load(path)
    store = SecretStore(MemoryKeyring())
    for conn in config.connections:
        store.set(conn.secret_ref, sql.password)
    store.set(SecretRef("tdb/e2e-key-postgres"), eval_env.passphrase)

    results: dict[str, int] = {}
    for conn in config.connections:
        password = store.get(conn.secret_ref).reveal()
        passphrase = None
        if conn.id == "e2e-postgres":
            passphrase = store.get(SecretRef("tdb/e2e-key-postgres")).reveal()
        kwargs = {"ssh_bin": eval_env.ssh_bin} if conn.tunnel.kind.value == "ssh" else {}
        tunnel = make_tunnel(conn, passphrase, **kwargs)
        try:
            endpoint = tunnel.open()
            driver = open_driver(conn, password, endpoint)
            try:
                text, expected_flag = QUERIES[conn.id]
                page = driver.execute(Statement(text)).fetch(10)
            finally:
                driver.close()
        finally:
            tunnel.close()
        exact = page.rows == ((42, "tdb", expected_flag),) and [c.name for c in page.columns] == [
            "respuesta",
            "nombre",
            "ok",
        ]
        results[conn.id] = int(exact)
    record.check(
        "e2e_phase1",
        {"connections": len(config.connections), **{k: v for k, v in results.items()}},
        {
            "connections": ("==", 3),
            "e2e-mysql": ("==", 1),
            "e2e-postgres": ("==", 1),
            "e2e-mariadb": ("==", 1),
        },
    )
