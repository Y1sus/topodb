# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Esquema SQLite del historial (tabla entries, índice FTS5 y triggers) y su versión.
from __future__ import annotations

SCHEMA_VERSION = 1

DDL = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    ts_key TEXT NOT NULL,
    connection_id TEXT NOT NULL,
    environment TEXT NOT NULL,
    text TEXT NOT NULL,
    kind TEXT NOT NULL,
    outcome TEXT NOT NULL,
    action TEXT NOT NULL,
    risks TEXT NOT NULL,
    "tables" TEXT NOT NULL,
    confirmed INTEGER NOT NULL,
    redacted INTEGER NOT NULL,
    rows_affected INTEGER,
    elapsed REAL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_entries_ts ON entries(ts_key, id);
CREATE INDEX IF NOT EXISTS idx_entries_connection ON entries(connection_id);
CREATE INDEX IF NOT EXISTS idx_entries_environment ON entries(environment);
CREATE INDEX IF NOT EXISTS idx_entries_outcome ON entries(outcome);
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    text, error, "tables",
    content='entries', content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
    INSERT INTO entries_fts(rowid, text, error, "tables")
    VALUES (new.id, new.text, new.error, new."tables");
END;
CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, text, error, "tables")
    VALUES ('delete', old.id, old.text, old.error, old."tables");
END;
CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, text, error, "tables")
    VALUES ('delete', old.id, old.text, old.error, old."tables");
    INSERT INTO entries_fts(rowid, text, error, "tables")
    VALUES (new.id, new.text, new.error, new."tables");
END;
PRAGMA user_version = 1;
COMMIT;
"""

COLUMNS = (
    "id, ts, connection_id, environment, text, kind, outcome, action, risks, "
    '"tables", confirmed, redacted, rows_affected, elapsed, error'
)
