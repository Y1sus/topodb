# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Redacción del historial ya guardado: filas como las dejó el redactor viejo, insertadas por SQL.
from __future__ import annotations

import sqlite3

import pytest
from history_support import raw_bytes
from tdb_history.__main__ import main
from tdb_history.errors import HistoryError
from tdb_history.reredact import reredact
from tdb_history.schema import DDL

# En minúsculas y alfanumérico: FTS indexa así y un resto en el índice se vería.
CANARY = "zqxcanario7781"
SET_OLD = f"SET @s = 'CREATE USER u IDENTIFIED BY ''{CANARY}'''"
PREPARE_OLD = rf"PREPARE st FROM 'ALTER USER u IDENTIFIED BY \'{CANARY}\'***'"
OLD = [
    (SET_OLD, f"ERROR near '{CANARY}' at line 1", "2026-05-20T10:00:00Z"),
    (PREPARE_OLD, None, "2026-05-21T10:00:00Z"),
    (SET_OLD, None, "2001-01-01T00:00:00Z"),  # fuera de la retención: no debe podarse
]


def old_history(path, filler: int = 300) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA secure_delete = ON")
    conn.executescript(DDL)
    when = "2026-05-01T00:00:00Z"
    benign = [
        (" ".join(("SELECT", f"columna{i}", "FROM", f"tabla{i}")), None, when) for i in range(99)
    ]
    rows = benign[:50] + OLD + (benign * (filler // 99 + 1))[: filler - 50]
    for text, error, ts in rows:
        conn.execute(
            "INSERT INTO entries (ts, ts_key, connection_id, environment, text, kind, outcome,"
            ' action, risks, "tables", confirmed, redacted, error)'
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, ts, "c", "local", text, "other", "completed", "allow", "[]", "[]", 0, 0, error),
        )
    conn.close()


def query(path, sql, *params):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def hits(path) -> int:
    sql = "SELECT count(*) FROM entries_fts WHERE entries_fts MATCH ?"
    return query(path, sql, f'"{CANARY}"')[0][0]


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "history.sqlite"
    old_history(p)
    assert CANARY.encode() in raw_bytes(p) and hits(p) == 3
    return p


def test_solo_contar_no_modifica_ni_poda(path):
    before = path.read_bytes()
    report = reredact(path)
    assert (report.total, report.changed, report.text_changes, report.error_changes) == (
        303,
        3,
        3,
        1,
    )
    assert not report.applied and path.read_bytes() == before
    assert query(path, "SELECT count(*) FROM entries")[0][0] == 303 and hits(path) == 3


def test_aplicar_borra_la_clave_de_tabla_indice_y_disco(path):
    report = reredact(path, apply=True)
    assert report.changed == 3 and report.purged
    stored = query(path, "SELECT text, error, redacted FROM entries WHERE redacted = 1")
    assert [r[0] for r in stored] == ["SET @s = '***'", "PREPARE st FROM '***'", "SET @s = '***'"]
    assert CANARY not in str(stored) and hits(path) == 0
    assert CANARY.encode() not in raw_bytes(path).lower()
    assert query(path, "SELECT count(*) FROM entries")[0][0] == 303
    found = "SELECT count(*) FROM entries_fts WHERE entries_fts MATCH 'columna1'"
    assert query(path, found)[0][0] > 0
    assert query(path, "PRAGMA integrity_check")[0][0] == "ok"
    again = reredact(path, apply=True)
    assert again.changed == 0 and again.purged


def test_con_un_lector_abierto_avisa_que_quedo_incompleto(path, capsys):
    reader = sqlite3.connect(path, isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM entries").fetchone()
    try:
        assert main(["--path", str(path), "--apply"], timeout=0.1) == 1
        assert "INCOMPLETO" in capsys.readouterr().out
    finally:
        reader.close()
    assert main(["--path", str(path), "--apply"]) == 0
    assert CANARY.encode() not in raw_bytes(path).lower()


def test_la_salida_solo_lleva_conteos(path, capsys):
    (path.parent / "history.sqlite.corrupt-20260101T000000Z").write_bytes(b"x")
    assert main(["--path", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Por redactar: 3 (sentencia: 3, error: 1)" in out and "corrupt-2026" in out
    assert CANARY not in out and "IDENTIFIED" not in out


def test_no_crea_el_archivo_y_un_archivo_ajeno_falla_sin_tocarlo(tmp_path, capsys):
    missing = tmp_path / "no.sqlite"
    assert main(["--path", str(missing), "--apply"]) == 0 and not missing.exists()
    junk = tmp_path / "junk.sqlite"
    junk.write_bytes(b"esto no es sqlite" * 100)
    with pytest.raises(HistoryError):
        reredact(junk, apply=True)
    assert main(["--path", str(junk)]) == 2
    assert junk.read_bytes() == b"esto no es sqlite" * 100
    assert list(tmp_path.glob("*.corrupt-*")) == []
