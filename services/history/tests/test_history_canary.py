# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Canario: un secreto registrado no aparece en .sqlite, -wal, -shm ni en ninguna tabla.
import itertools

import pytest
from history_support import clock, dump_tables, fts_terms, make, raw_bytes
from tdb_history import HistoryStore

CANARY = "CANARYsecretoXyZ9981"

STATEMENTS = [
    "CREATE USER 'app'@'%' IDENTIFIED BY '{C}'",
    "ALTER USER app IDENTIFIED WITH mysql_native_password BY '{C}'",
    "SET PASSWORD FOR 'x'@'h' = PASSWORD('{C}')",
    "ALTER ROLE app WITH ENCRYPTED PASSWORD '{C}'",
    "CREATE ROLE app PASSWORD $${C}$$",
    "SELECT dblink_connect('host=h user=u password={C}')",
    "INSERT INTO users (name, password) VALUES ('bob', '{C}')",
    "SELECT 'postgres://u:{C}@h/db'",
    "-- password: {C}\nSELECT 1",
    'UPDATE cfg SET api_key = "{C}" WHERE id = 1',
]


def _assert_clean(path):
    blob = raw_bytes(path)
    assert CANARY.encode() not in blob
    assert CANARY.lower().encode() not in blob.lower()
    assert CANARY not in dump_tables(path)
    assert not [
        t for t in fts_terms(path) if CANARY.lower() in t or t in CANARY.lower() and len(t) > 8
    ]


def test_canario_en_text_y_error(tmp_path):
    p = tmp_path / "h.sqlite"
    with HistoryStore(p, clock=clock) as s:
        for sql in STATEMENTS:
            text = sql.replace("{C}", CANARY)
            s.record(make(text=text))
            s.record(make(text=text, error=f"error cerca de '{text}'"))
            s.record(make(text="SELECT 1", error=f"fallo password={CANARY}"))
        assert p.with_name("h.sqlite-wal").exists()
        _assert_clean(p)
        assert s.search(CANARY) == []
        for e in s.search(limit=1000):
            assert CANARY not in (e.text + (e.error or ""))
    _assert_clean(p)


def test_canario_tras_prune_clear_y_reabrir(tmp_path):
    p = tmp_path / "h.sqlite"
    with HistoryStore(p, clock=clock, max_entries=5) as s:
        for sql, _ in itertools.product(STATEMENTS, range(2)):
            s.record(make(text=sql.replace("{C}", CANARY)))
        s.prune()
        _assert_clean(p)
        s.clear()
        _assert_clean(p)
    with HistoryStore(p, clock=clock) as s:
        s.record(make(text=STATEMENTS[0].replace("{C}", CANARY)))
        _assert_clean(p)


def test_canario_en_tablas_y_conexion_no_aplica_pero_no_se_filtra_texto_original(tmp_path):
    p = tmp_path / "h.sqlite"
    with HistoryStore(p, clock=clock) as s:
        s.record(make(text=STATEMENTS[0].replace("{C}", CANARY), tables=("users",)))
        assert "IDENTIFIED BY '***'" in s.search()[0].text
    _assert_clean(p)


@pytest.mark.parametrize("sql", STATEMENTS)
def test_canario_por_sentencia(tmp_path, sql):
    p = tmp_path / "h.sqlite"
    with HistoryStore(p, clock=clock) as s:
        s.record(make(text=sql.replace("{C}", CANARY)))
        _assert_clean(p)
        assert s.search()[0].redacted
