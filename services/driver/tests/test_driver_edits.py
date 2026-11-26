# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de apply_changes: transacción única, 1 fila por cambio, read_only e inyección.
import random
import threading

import pytest
from bson import ObjectId
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Hold, Result, make_conn
from driver_mongo_fakes import FakeMongoServer, result
from pymongo import errors as mongo_errors
from tdb_contracts import ChangeSet, EditKind, Engine, RowChange
from tdb_driver import (
    ConnectionLost,
    DriverError,
    EditError,
    QueryCancelled,
    QueryError,
    StatementRejected,
    open_driver,
    render_changes,
)
from tdb_driver.edits import count_step, sql_step

UPD = RowChange(EditKind.UPDATE, {"id": 5}, {"name": "x"})
INS = RowChange(EditKind.INSERT, {}, {"name": "y"})
DEL = RowChange(EditKind.DELETE, {"id": 7}, {})
SQL_UPD = "UPDATE `t` SET `name` = %s WHERE `id` = %s"
SQL_INS = "INSERT INTO `t` (`name`) VALUES (%s)"
SQL_DEL = "DELETE FROM `t` WHERE `id` = %s"
SQL_CNT = "SELECT COUNT(*) FROM `t` WHERE `id` = %s"


def cs(*changes, table="t", database=None):
    return ChangeSet(table, database, changes)


def mysql(read_only=False):
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect, read_only=read_only)
    return srv, drv


def pg(read_only=False):
    srv = FakePgServer()
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, connect_factory=srv.connect, read_only=read_only
    )
    return srv, drv


def mongo(read_only=False):
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, ("127.0.0.1", 40001), database="app",
        connect_factory=srv.connect, read_only=read_only,
    )  # fmt: skip
    return srv, drv


def ops(srv):
    return [(q, a) for _, q, a in srv.log if q in ("BEGIN", "COMMIT", "ROLLBACK") or "`t`" in q]


def test_mysql_update_insert_delete_en_una_transaccion_con_parametros():
    srv, drv = mysql()
    for text in (SQL_UPD, SQL_INS, SQL_DEL):
        srv.on(text, Result(rowcount=1))
    assert drv.apply_changes(cs(UPD, INS, DEL)) == 3
    assert ops(srv) == [
        ("BEGIN", None),
        (SQL_UPD, ("x", 5)),
        (SQL_INS, ("y",)),
        (SQL_DEL, (7,)),
        ("COMMIT", None),
    ]
    assert not drv.in_transaction


def test_mysql_cero_filas_en_delete_hace_rollback_y_nombra_la_clave():
    srv, drv = mysql()
    srv.on(SQL_UPD, Result(rowcount=1))
    srv.on(SQL_DEL, Result(rowcount=0))
    with pytest.raises(EditError) as exc:
        drv.apply_changes(cs(UPD, DEL))
    assert exc.value.index == 1
    assert "cambio 2 de 2" in str(exc.value) and "id = 7" in str(exc.value)
    names = [q for q, _ in ops(srv)]
    assert names[-1] == "ROLLBACK" and "COMMIT" not in names


def test_mysql_update_al_mismo_valor_da_0_pero_la_fila_existe_se_acepta():
    srv, drv = mysql()
    srv.on(SQL_UPD, Result(rowcount=0))
    srv.on(SQL_CNT, Result(cols=[("n", 8, "int")], rows=[(1,)]))
    assert drv.apply_changes(cs(UPD)) == 1
    assert [q for q, _ in ops(srv)][-1] == "COMMIT"


def test_mysql_update_de_fila_inexistente_o_duplicada_hace_rollback():
    for rowcount, counted in ((0, 0), (2, None), (0, 2)):
        srv, drv = mysql()
        srv.on(SQL_UPD, Result(rowcount=rowcount))
        srv.on(SQL_CNT, Result(cols=[("n", 8, "int")], rows=[(counted or 0,)]))
        with pytest.raises(EditError):
            drv.apply_changes(cs(UPD))
        assert [q for q, _ in ops(srv)][-1] == "ROLLBACK"


def test_mysql_error_del_servidor_hace_rollback_con_indice():
    srv, drv = mysql()
    srv.on(SQL_UPD, Result(rowcount=1))
    srv.on(SQL_INS, __import__("pymysql").err.IntegrityError(1062, "Duplicate entry"))
    with pytest.raises(EditError) as exc:
        drv.apply_changes(cs(UPD, INS))
    assert exc.value.index == 1 and exc.value.code == 1062
    assert [q for q, _ in ops(srv)][-1] == "ROLLBACK"


def test_pg_update_ok_y_cero_filas_rollback():
    srv, drv = pg()
    upd = 'UPDATE "t" SET "name" = %s WHERE "id" = %s'
    srv.on(upd, Result(rowcount=1))
    assert drv.apply_changes(cs(UPD)) == 1
    names = [q for _, q, _ in srv.log if q in ("BEGIN", "COMMIT", "ROLLBACK")]
    assert names == ["BEGIN", "COMMIT"]
    assert (upd in srv.queries()) and ("x", 5) in [a for _, q, a in srv.log if q == upd]
    srv, drv = pg()
    srv.on(upd, Result(rowcount=0))
    with pytest.raises(EditError, match="afectaron 0"):
        drv.apply_changes(cs(UPD))
    assert [q for _, q, _ in srv.log if q in ("COMMIT", "ROLLBACK")] == ["ROLLBACK"]


def test_pg_conexion_caida_al_confirmar_dice_que_no_se_sabe():
    srv, drv = pg()
    srv.on('INSERT INTO "t" ("name") VALUES (%s)', Result(rowcount=1))
    drv._raw.commit = lambda: (_ for _ in ()).throw(OSError("túnel caído"))
    with pytest.raises(ConnectionLost, match="no se sabe"):
        drv.apply_changes(cs(INS))


@pytest.mark.parametrize("make", [mysql, pg, mongo])
def test_read_only_se_rechaza_en_el_driver_sin_tocar_el_servidor(make):
    srv, drv = make(read_only=True)
    with pytest.raises(StatementRejected, match="solo lectura"):
        drv.apply_changes(cs(UPD))
    sent = srv.names("update_one") if make is mongo else srv.queries()
    assert not [q for q in sent if "UPDATE" in str(q)] and not (make is mongo and sent)


def test_transaccion_abierta_se_rechaza():
    srv, drv = mysql()
    drv.begin()
    with pytest.raises(DriverError, match="transacción abierta"):
        drv.apply_changes(cs(UPD))


def test_mongo_un_cambio_sin_transaccion_con_filtro_por_clave_y_set():
    srv, drv = mongo()
    srv.results["count_documents"] = 1
    srv.results["update_one"] = result(matched_count=1, modified_count=1)
    assert drv.apply_changes(cs(UPD, table="c", database="app")) == 1
    (call,) = srv.names("update_one")
    assert call[3] == ({"id": 5}, {"$set": {"name": "x"}})
    assert not srv.names("tx_start")


def test_mongo_varios_cambios_en_transaccion_y_aborta_si_uno_no_afecta_1():
    srv, drv = mongo()
    srv.results.update(
        count_documents=1,
        update_one=result(matched_count=1, modified_count=1),
        insert_one=result(inserted_id=1),
        delete_one=result(deleted_count=1),
    )
    assert drv.apply_changes(cs(UPD, INS, DEL, table="c")) == 3
    assert [c[0] for c in srv.calls if c[0].startswith("tx_")] == ["tx_start", "tx_commit"]
    srv, drv = mongo()
    srv.results.update(count_documents=2)
    with pytest.raises(EditError, match="afectaron 2") as exc:
        drv.apply_changes(cs(UPD, DEL, table="c"))
    assert exc.value.index == 0
    assert "tx_abort" in [c[0] for c in srv.calls] and not srv.names("update_one")


def test_mongo_sin_replica_set_con_varios_cambios_falla_claro_sin_aplicar():
    srv, drv = mongo()
    srv.results["count_documents"] = 1
    srv.errors["update_one"] = mongo_errors.OperationFailure(
        "Transaction numbers are only allowed on a replica set member or mongos", 20, {}
    )
    with pytest.raises(QueryError, match="no admite transacciones"):
        drv.apply_changes(cs(UPD, DEL, table="c"))
    assert not srv.names("delete_one")


def test_mongo_id_hex_busca_objectid_o_texto_y_rechaza_operadores_y_enteros_enormes():
    srv, drv = mongo()
    hexid = "507f1f77bcf86cd799439011"
    srv.results.update(count_documents=1, delete_one=result(deleted_count=1))
    drv.apply_changes(cs(RowChange(EditKind.DELETE, {"_id": hexid}, {}), table="c"))
    (call,) = srv.names("delete_one")
    assert call[3] == ({"_id": {"$in": [ObjectId(hexid), hexid]}},)
    for bad in (
        RowChange(EditKind.DELETE, {"$where": "sleep(9999)"}, {}),
        RowChange(EditKind.UPDATE, {"id": 1}, {"$inc": 1}),
        RowChange(EditKind.UPDATE, {"id": 1}, {"a.b": 1}),
        RowChange(EditKind.UPDATE, {"id": 1}, {"n": 2**63}),
    ):
        with pytest.raises(StatementRejected):
            drv.apply_changes(cs(bad, table="c"))
    assert len(srv.names("delete_one")) == 1


HOSTILE = ["a%s", "100%", "%%", "x`; DROP TABLE t; --", 'q"uote', "ñ ", "é'", "$ne", "a.b"]


def test_nombres_y_valores_hostiles_no_llegan_al_texto_ejecutable_ni_rompen_los_marcadores():
    rng = random.Random(20260101)  # noqa: S311
    for engine in (Engine.MYSQL, Engine.POSTGRESQL):
        for _ in range(60):
            col, key = rng.choice(HOSTILE), rng.choice(HOSTILE)
            marker = f"VALOR'; DROP TABLE x; --{rng.random()}"
            change = RowChange(EditKind.UPDATE, {key: marker}, {col: marker, "z": marker})
            chg = cs(change, table=rng.choice(HOSTILE), database=rng.choice(HOSTILE))
            for step in (sql_step(engine, chg, change), count_step(engine, chg, change)):
                assert marker not in step.sql
                filled = step.sql % tuple("0" for _ in step.params)
                assert filled.count("0") >= len(step.params)
            (shown,) = render_changes(engine, chg)
            quoted = marker.replace("'", "\\'" if engine is Engine.MYSQL else "''")
            assert quoted in shown


def test_el_valor_nunca_va_en_el_texto_de_la_consulta_enviada():
    srv, drv = mysql()
    evil = "'; DROP TABLE t; --"
    change = RowChange(EditKind.UPDATE, {"id": 5}, {"name": evil})
    srv.on(SQL_UPD, Result(rowcount=1))
    drv.apply_changes(cs(change))
    assert all(evil not in q for q in srv.queries())
    assert (SQL_UPD, (evil, 5)) in [(q, a) for _, q, a in srv.log]


MIXED = RowChange(
    EditKind.UPDATE,
    {"id": 5},
    {"a": None, "b": True, "c": 5, "d": 1.5, "e": "s", "f": b"\x00\xff"},
)
TYPES = [type(None), bool, int, float, str, bytes, int]


def test_los_tipos_viajan_vinculados_con_su_tipo_exacto_y_se_muestran_bien():
    srv, drv = mysql()
    srv.on(
        "UPDATE `t` SET `a` = %s, `b` = %s, `c` = %s, `d` = %s, `e` = %s, `f` = %s WHERE `id` = %s",
        Result(rowcount=1),
    )
    drv.apply_changes(cs(MIXED))
    (args,) = [a for _, q, a in srv.log if q.startswith("UPDATE")]
    assert [type(v) for v in args] == TYPES and args[-2] == b"\x00\xff"
    (shown,) = render_changes(Engine.MYSQL, cs(MIXED))
    assert "`a` = NULL, `b` = TRUE, `c` = 5, `d` = 1.5, `e` = 's', `f` = X'00ff'" in shown

    srv, drv = pg()
    srv.on(
        'UPDATE "t" SET "a" = %s, "b" = %s, "c" = %s, "d" = %s, "e" = %s, "f" = %s WHERE "id" = %s',
        Result(rowcount=1),
    )
    drv.apply_changes(cs(MIXED))
    (args,) = [a for _, q, a in srv.log if q.startswith("UPDATE")]
    assert [type(v) for v in args] == TYPES
    assert "'\\x00ff'::bytea" in render_changes(Engine.POSTGRESQL, cs(MIXED))[0]

    srv, drv = mongo()
    srv.results.update(count_documents=1, update_one=result(matched_count=1))
    drv.apply_changes(cs(MIXED, table="c"))
    (call,) = srv.names("update_one")
    values = call[3][1]["$set"]
    assert [type(v) for v in values.values()] == TYPES[:-1] and list(values) == list("abcdef")
    assert 'BinData(0, "AP8=")' in render_changes(Engine.MONGODB, cs(MIXED, table="c"))[0]


def test_cancelar_entre_cambios_hace_rollback_sin_aplicar_el_resto():
    srv, drv = mysql()
    hold = Hold(soft=Result(rowcount=1))
    srv.on(SQL_UPD, hold)
    srv.on(SQL_DEL, Result(rowcount=1))
    out = []

    def work():
        try:
            drv.apply_changes(cs(UPD, DEL))
        except Exception as exc:  # noqa: BLE001
            out.append(exc)

    worker = threading.Thread(target=work)
    worker.start()
    assert hold.started.wait(1.5)
    drv.cancel()
    worker.join(3)
    assert not worker.is_alive() and isinstance(out[0], QueryCancelled)
    names = [q for q, _ in ops(srv)]
    assert SQL_DEL not in names and names[-1] == "ROLLBACK"


def test_mongo_preview_admite_texto_vacio_y_nul():
    cs = ChangeSet("t", None, (RowChange(EditKind.INSERT, {}, {"a": "", "b": "x\x00"}),))
    (text,) = render_changes(Engine.MONGODB, cs)
    assert text.endswith('insertOne({"a": "", "b": "x\\u0000"})')
