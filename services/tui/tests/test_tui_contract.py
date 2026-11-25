# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato con la sesión real: la firma de open_session acepta lo que la tui le pasa.
import inspect

from tdb_contracts import Connection, Environment, Policy
from tdb_session import open_session
from tdb_session.api import Session
from tdb_tui.app import default_factory


def test_open_session_acepta_los_kwargs_que_pasa_la_tui():
    conn = Connection.from_dict(
        {
            "id": "a",
            "name": "A",
            "engine": "mysql",
            "host": "h",
            "port": 1,
            "user": "u",
            "environment": "e",
        }
    )
    sig = inspect.signature(open_session)
    sig.bind(
        conn,
        Environment("e", "#ffffff", "p"),
        Policy("p"),
        secrets=None,
        password_prompt=lambda: "x",
        on_event=lambda ev: None,
    )


def test_la_fabrica_por_defecto_es_open_session():
    assert default_factory() is open_session


def test_session_protocol_tiene_lo_que_usa_la_tui():
    needed = {
        "plan", "run", "list_databases", "list_tables", "describe", "use_database",
        "begin", "commit", "rollback", "cancel", "reconnect", "close",
        "state", "in_transaction", "read_only",
    }  # fmt: skip
    assert needed <= set(dir(Session))
