# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: cada tipo de riesgo y kind, por dialecto.
import pytest
from sqlparse_helpers import ALL, MY, PG, K, R, one

DWW = {R.DELETE_WITHOUT_WHERE, R.WRITE}
UWW = {R.UPDATE_WITHOUT_WHERE, R.WRITE}
SWL = {R.SELECT_WITHOUT_WHERE_OR_LIMIT}
DROP = {R.DROP, R.DDL, R.WRITE}
TRUNC = {R.TRUNCATE, R.DDL, R.WRITE}
DDL = {R.DDL, R.WRITE}
W = {R.WRITE}

COMMON = [
    ("DELETE FROM t", K.DELETE, DWW),
    ("delete from t", K.DELETE, DWW),
    ("DeLeTe\n\tFrOm\n\tT", K.DELETE, DWW),
    ("DELETE FROM t WHERE id = 1", K.DELETE, W),
    ("DELETE FROM t WHERE id IN (SELECT id FROM u)", K.DELETE, W),
    ("DELETE FROM t WHERE EXISTS (SELECT 1 FROM u)", K.DELETE, W),
    ("UPDATE t SET a = 1", K.UPDATE, UWW),
    ("UPDATE t SET a = 1 WHERE b = 2", K.UPDATE, W),
    ("UPDATE t SET a = (SELECT MAX(x) FROM u) WHERE id = 1", K.UPDATE, W),
    ("INSERT INTO t VALUES (1)", K.INSERT, W),
    ("INSERT INTO t SELECT * FROM u", K.INSERT, W),
    ("SELECT * FROM t", K.SELECT, SWL),
    ("SELECT * FROM t WHERE a = 1", K.SELECT, set()),
    ("SELECT * FROM t LIMIT 5", K.SELECT, set()),
    ("SELECT 1", K.SELECT, set()),
    ("SELECT a FROM t1 UNION SELECT a FROM t2", K.SELECT, SWL),
    ("SELECT a FROM t1 UNION SELECT a FROM t2 LIMIT 3", K.SELECT, set()),
    ("SELECT * FROM t JOIN u ON t.i = u.i", K.SELECT, SWL),
    ("SELECT * FROM t JOIN u ON t.i = u.i WHERE u.x = 1", K.SELECT, set()),
    ("WITH x AS (SELECT * FROM t) SELECT * FROM x", K.SELECT, SWL),
    ("DROP TABLE t", K.DDL, DROP),
    ("DROP TABLE IF EXISTS a, b", K.DDL, DROP),
    ("DROP DATABASE d", K.DDL, DROP),
    ("DROP VIEW v", K.DDL, DROP),
    ("DROP USER u", K.DDL, DROP),
    ("TRUNCATE TABLE t", K.DDL, TRUNC),
    ("TRUNCATE t", K.DDL, TRUNC),
    ("TRUNCATE TABLE a, b", K.DDL, TRUNC),
    ("CREATE TABLE t (id INT)", K.DDL, DDL),
    ("CREATE OR REPLACE VIEW v AS SELECT 1", K.DDL, DDL),
    ("CREATE INDEX i ON t (a)", K.DDL, DDL),
    ("ALTER TABLE t ADD COLUMN c INT", K.DDL, DDL),
    ("ALTER TABLE t DROP COLUMN c", K.DDL, DDL),
    ("GRANT SELECT ON t TO u", K.DDL, DDL),
    ("REVOKE SELECT ON t FROM u", K.DDL, DDL),
    ("CREATE USER u", K.DDL, DDL),
    ("ALTER ROLE r", K.DDL, DDL),
    ("SHOW TABLES", K.SELECT, set()),
    ("DESCRIBE t", K.SELECT, set()),
    ("USE db", K.OTHER, set()),
    ("SET @a = 1", K.OTHER, set()),
    ("SET GLOBAL x = 1", K.OTHER, W),
    ("BEGIN", K.OTHER, set()),
    ("START TRANSACTION", K.OTHER, set()),
    ("COMMIT", K.OTHER, set()),
    ("ROLLBACK", K.OTHER, set()),
    ("SAVEPOINT s", K.OTHER, set()),
]


@pytest.mark.parametrize("engine", ALL)
@pytest.mark.parametrize(("sql", "kind", "expected"), COMMON)
def test_riesgos_comunes(sql, kind, expected, engine):
    s = one(sql, engine)
    assert (s.kind, set(s.risks)) == (kind, expected)


MYSQL_ONLY = [
    ("DELETE FROM t ORDER BY a LIMIT 5", K.DELETE, DWW),
    ("DELETE FROM t WHERE a = 1 ORDER BY b LIMIT 5", K.DELETE, W),
    ("DELETE t1 FROM t1 JOIN t2 ON t1.id = t2.id", K.DELETE, DWW),
    ("DELETE t1 FROM t1 JOIN t2 ON t1.id = t2.id WHERE t2.x = 1", K.DELETE, W),
    ("UPDATE a JOIN b ON a.id = b.id SET a.x = 1", K.UPDATE, UWW),
    ("UPDATE a JOIN b ON a.id = b.id SET a.x = 1 WHERE b.y = 2", K.UPDATE, W),
    ("UPDATE a, b SET a.x = b.x WHERE a.id = b.id", K.UPDATE, W),
    ("UPDATE t SET a = 1 ORDER BY b LIMIT 2", K.UPDATE, UWW),
    ("INSERT INTO t VALUES (1) ON DUPLICATE KEY UPDATE x = 1", K.INSERT, W),
    ("INSERT IGNORE INTO t VALUES (1)", K.INSERT, W),
    ("REPLACE INTO t VALUES (1)", K.INSERT, W),
    ("RENAME TABLE a TO b", K.DDL, DDL),
    ("SELECT * FROM t LIMIT 5, 10", K.SELECT, set()),
    ("SELECT a INTO @v FROM t WHERE id = 1", K.SELECT, set()),
    ("SELECT * FROM t INTO OUTFILE '/tmp/x'", K.OTHER, W | SWL | {R.UNCLASSIFIED}),
    ("SELECT * INTO OUTFILE '/tmp/x' FROM t", K.OTHER, W | SWL | {R.UNCLASSIFIED}),
    ("SELECT * FROM t INTO DUMPFILE '/tmp/x'", K.OTHER, W | SWL | {R.UNCLASSIFIED}),
    ("LOAD DATA INFILE '/tmp/x' INTO TABLE t", K.INSERT, W),
    ("LOAD XML INFILE 'x' INTO TABLE t", K.INSERT, W),
    ("SELECT 1 FROM DUAL", K.SELECT, set()),
    ("DELETE FROM `where`", K.DELETE, DWW),
    ("DELETE FROM t WHERE `where` = 1", K.DELETE, W),
    ("UPDATE `set` SET `where` = 1", K.UPDATE, UWW),
    ("SELECT `from` FROM t WHERE `where` = 1", K.SELECT, set()),
]


@pytest.mark.parametrize("engine", MY)
@pytest.mark.parametrize(("sql", "kind", "expected"), MYSQL_ONLY)
def test_riesgos_mysql(sql, kind, expected, engine):
    s = one(sql, engine)
    assert (s.kind, set(s.risks)) == (kind, expected)


POSTGRES_ONLY = [
    ("DELETE FROM a USING b WHERE a.id = b.id", K.DELETE, W),
    ("DELETE FROM a USING b", K.DELETE, DWW),
    ("DELETE FROM ONLY t", K.DELETE, DWW),
    ("DELETE FROM t RETURNING id", K.DELETE, DWW),
    ("UPDATE t SET a = u.a FROM u WHERE t.id = u.id", K.UPDATE, W),
    ("UPDATE t SET a = u.a FROM u", K.UPDATE, UWW),
    ("UPDATE t SET a = 1 RETURNING *", K.UPDATE, UWW),
    ("INSERT INTO t VALUES (1) ON CONFLICT (a) DO UPDATE SET b = 1", K.INSERT, W),
    ("INSERT INTO t VALUES (1) RETURNING *", K.INSERT, W),
    ("TABLE t", K.SELECT, SWL),
    ("SELECT * FROM t LIMIT ALL", K.SELECT, SWL),
    ("SELECT * FROM t LIMIT NULL", K.SELECT, SWL),
    ("SELECT * FROM t OFFSET 5", K.SELECT, SWL),
    ("SELECT * FROM t FETCH FIRST 5 ROWS ONLY", K.SELECT, set()),
    ("SELECT * FROM t OFFSET 5 ROWS FETCH NEXT 5 ROWS ONLY", K.SELECT, set()),
    ("SELECT * INTO t2 FROM t WHERE a = 1", K.INSERT, W),
    ("SELECT * INTO t2 FROM t", K.INSERT, W | SWL),
    ("MERGE INTO a USING b ON a.id = b.id WHEN MATCHED THEN DELETE", K.OTHER, W),
    ("MERGE INTO a USING b ON 1=1 WHEN MATCHED THEN DELETE", K.OTHER, DWW),
    ("MERGE INTO a USING b ON 1=1 WHEN MATCHED THEN UPDATE SET x = 1", K.OTHER, UWW),
    ("COMMENT ON TABLE t IS 'x'", K.DDL, DDL),
    ("COPY t FROM '/tmp/x'", K.INSERT, W),
    ("COPY t TO '/tmp/x'", K.OTHER, W | {R.UNCLASSIFIED}),
    ("COPY t TO PROGRAM 'cmd'", K.OTHER, W | {R.UNCLASSIFIED}),
    ("COPY t FROM PROGRAM 'cmd'", K.OTHER, W | {R.UNCLASSIFIED}),
    ("VALUES (1), (2)", K.SELECT, set()),
    ("VACUUM t", K.OTHER, W),
    ("REINDEX TABLE t", K.OTHER, W),
]


@pytest.mark.parametrize(("sql", "kind", "expected"), POSTGRES_ONLY)
def test_riesgos_postgres(sql, kind, expected):
    s = one(sql, PG)
    assert (s.kind, set(s.risks)) == (kind, expected)


def test_alter_drop_column_no_es_drop():
    assert R.DROP not in one("ALTER TABLE t DROP COLUMN c").risks


def test_on_duplicate_key_update_no_es_update_sin_where():
    assert (
        R.UPDATE_WITHOUT_WHERE
        not in one("INSERT INTO t VALUES (1) ON DUPLICATE KEY UPDATE x = 1").risks
    )


@pytest.mark.parametrize(
    ("sql", "tables"),
    [
        ("DELETE FROM db.t WHERE a = 1", ("db.t",)),
        ("SELECT * FROM b JOIN a ON a.i = b.i WHERE a.x = 1", ("a", "b")),
        ("SELECT * FROM t WHERE id IN (SELECT id FROM t)", ("t",)),
        ("WITH c AS (SELECT * FROM t WHERE a = 1) SELECT * FROM c WHERE b = 1", ("t",)),
        ("TRUNCATE TABLE b, a", ("a", "b")),
        ("INSERT INTO d.t SELECT * FROM u WHERE a = 1", ("d.t", "u")),
        ("SELECT 1", ()),
    ],
)
def test_tablas_calificadas_unicas_y_ordenadas(sql, tables):
    assert one(sql).tables == tables
