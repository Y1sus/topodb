# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Datos de ejemplo compartidos por las pruebas del servicio config.
from tdb_contracts import SCHEMA_VERSION, Connection, Environment

VALID = (
    f"schema_version = {SCHEMA_VERSION}\n"
    + """\

[[environments]]
name = "develop"
color = "green"
policy = "relaxed"

[[environments]]
name = "production"
color = "#ff0000"
policy = "strict"

[[connections]]
id = "dev-pg"
name = "Dev PG"
folder = "Develop"
engine = "postgresql"
host = "localhost"
port = 5433
user = "dev"
environment = "develop"
secret_ref = "tdb/dev-pg"

[connections.tunnel]
kind = "ssh"

[connections.tunnel.ssh]
host = "bastion.example.com"
port = 2222

[[connections]]
id = "prod-my"
name = "Prod MySQL"
folder = "Production/Clientes"
engine = "mysql"
host = "10.0.0.5"
port = 3306
user = "app"
environment = "production"

[connections.tunnel]
kind = "none"
"""
)


def conn(cid: str, **over) -> Connection:
    data = {
        "id": cid,
        "name": cid.upper(),
        "engine": "mysql",
        "host": "localhost",
        "port": 3306,
        "user": "root",
        "environment": "develop",
        "folder": "",
        "tunnel": {"kind": "none"},
    }
    data.update(over)
    return Connection.from_dict(data)


def env(name: str = "develop") -> Environment:
    return Environment.from_dict({"name": name, "color": "green", "policy": "p"})
