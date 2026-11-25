# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals reales de MongoDB (Docker): paginación de 100 000 documentos, cancelación, read_only y auth.
# ruff: noqa: S101, S104
import gc
import os
import socket
import threading
import time
import uuid

import pytest

pytest.importorskip("tdb_driver")
pymongo = pytest.importorskip("pymongo")
from tdb_contracts import Connection, Statement  # noqa: E402
from tdb_driver import (  # noqa: E402
    ConnectError,
    ConnectionLost,
    StatementRejected,
    open_driver,
)

pytestmark = pytest.mark.eval

HOST = "127.0.0.1"
PORT = int(os.environ.get("TDB_EVAL_MONGO_PORT", "27117"))
USER, PASSWORD = "tdb_test", "tdb_test_pw"  # noqa: S105
DOCS = 100_000
PAGE = 5_000
PAD = "x" * 200
RSS_GROWTH_MAX_MB = 40.0
CANCEL_AFTER_S = 2.0
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
HEAVY = (
    "db.big.aggregate([{$lookup: {from: 'big', let: {n: '$n'}, as: 'x', pipeline: ["
    "{$match: {$expr: {$ne: ['$n', '$$n']}}}, {$group: {_id: null, c: {$sum: 1}}}]}}, "
    "{$group: {_id: null, t: {$sum: 1}}}], {allowDiskUse: true})"
)


def rss_mb() -> float:
    with open("/proc/self/statm", encoding="ascii") as fh:
        return int(fh.read().split()[1]) * PAGE_SIZE / 1024 / 1024


def conn(port: int = PORT, database: str | None = None) -> Connection:
    return Connection.from_dict(
        {
            "id": "eval-mongodb",
            "name": "eval mongodb",
            "engine": "mongodb",
            "host": HOST,
            "port": port,
            "user": USER,
            "environment": "local",
            **({"database": database} if database else {}),
        }
    )


def _unreachable(msg: str) -> None:
    if "TDB_EVAL_BASTION_PORT" in os.environ:
        pytest.fail(msg)
    pytest.skip(msg + " (levantar: docker compose -p tdb-evals up -d mongodb)")


@pytest.fixture(scope="module")
def seed_client():
    client = pymongo.MongoClient(
        host=HOST, port=PORT, username=USER, password=PASSWORD, authSource="admin",
        directConnection=True, serverSelectionTimeoutMS=2000,
    )  # fmt: skip
    deadline = time.monotonic() + 60
    while True:
        try:
            client.admin.command("ping")
            break
        except Exception:  # noqa: BLE001
            if time.monotonic() > deadline:
                client.close()
                _unreachable("MongoDB de evals no responde con autenticación")
            time.sleep(0.5)
    yield client
    client.close()


@pytest.fixture(scope="module")
def dbname(seed_client):
    name = f"tdb_eval_{uuid.uuid4().hex[:8]}"
    coll = seed_client[name]["big"]
    for start in range(0, DOCS, 10_000):
        coll.insert_many(
            [
                {"_id": i, "n": i, "g": i % 100, "s": f"doc-{i}", "o": {"k": i}, "pad": PAD}
                for i in range(start, start + 10_000)
            ],
            ordered=False,
        )
    seed_client[name]["small"].insert_many([{"_id": i, "v": i} for i in range(10)])
    yield name
    seed_client.drop_database(name)


@pytest.fixture
def drv(dbname):
    d = open_driver(conn(database=dbname), PASSWORD, database=dbname)
    yield d
    d.close()


def run(d, text, fetch=1000):
    cur = d.execute(Statement(text), fetch_size=fetch)
    page = cur.fetch()
    cur.close()
    return page


def test_conexion_y_listados(drv, dbname, record):
    assert drv.server_info().startswith("MongoDB ")
    assert drv.ping() is True
    assert dbname in drv.list_databases()
    assert drv.list_tables() == ["big", "small"]
    cols = {c.name: c.type_name for c in drv.describe("big")}
    assert cols == {
        "_id": "int",
        "g": "int",
        "n": "int",
        "o": "object",
        "pad": "string",
        "s": "string",
    }
    shown = run(drv, "show dbs")
    assert dbname in [r[0] for r in shown.rows]
    assert [r[0] for r in run(drv, "show collections").rows] == ["big", "small"]
    record.check(
        "driver_mongo_connect_lists",
        {"server_ok": 1, "tables": len(drv.list_tables())},
        {"server_ok": ("==", 1), "tables": ("==", 2)},
    )


def test_find_paginado_de_cien_mil_documentos_sin_crecer_memoria(drv, record):
    cur = drv.execute(Statement("db.big.find().sort({_id: 1})"), fetch_size=PAGE)
    gc.collect()
    baseline = peak = rss_mb()
    count = pages = expected = 0
    in_order = True
    while True:
        page = cur.fetch()
        pages += 1
        for row in page.rows:
            in_order &= row[0] == expected
            expected += 1
        count += len(page.rows)
        peak = max(peak, rss_mb())
        if not page.has_more:
            break
    cur.close()
    record.check(
        "driver_mongo_paging_100k",
        {
            "rows": count,
            "pages": pages,
            "rss_growth_mb": round(peak - baseline, 1),
            "in_order": int(in_order),
        },
        {
            "rows": ("==", DOCS),
            "pages": ("==", DOCS // PAGE),
            "rss_growth_mb": ("<", RSS_GROWTH_MAX_MB),
            "in_order": ("==", 1),
        },
    )


def _active_heavy(seed_client, dbname) -> int:
    stages = [
        {"$currentOp": {"allUsers": True}},
        {"$match": {"ns": f"{dbname}.big", "command.aggregate": "big"}},
    ]
    return len(list(seed_client.admin.aggregate(stages)))


@pytest.mark.timeout(60)
def test_cancelar_un_aggregate_pesado(drv, seed_client, dbname, record):
    out: dict = {}

    def worker() -> None:
        t0 = time.monotonic()
        try:
            drv.execute(Statement(HEAVY))
            out["outcome"] = "completed"
        except Exception as exc:  # noqa: BLE001
            out["outcome"] = type(exc).__name__
        out["total"] = time.monotonic() - t0
        out["ended"] = time.monotonic()

    th = threading.Thread(target=worker)
    th.start()
    deadline = time.monotonic() + 10
    while not _active_heavy(seed_client, dbname) and time.monotonic() < deadline:
        time.sleep(0.1)
    visible = int(_active_heavy(seed_client, dbname) > 0)
    time.sleep(CANCEL_AFTER_S)
    t_cancel = time.monotonic()
    drv.cancel()
    th.join(15)
    assert not th.is_alive()
    gone = 0
    for _ in range(30):
        if not _active_heavy(seed_client, dbname):
            gone = 1
            break
        time.sleep(0.1)
    reuse = run(drv, "db.small.countDocuments()").rows
    record.check(
        "driver_mongo_cancel_aggregate",
        {
            "outcome_cancelled": int(out["outcome"] == "QueryCancelled"),
            "visible_before_cancel": visible,
            "seconds_after_cancel": round(out["ended"] - t_cancel, 2),
            "gone_from_server": gone,
            "connection_reusable": int(reuse == ((10,),)),
        },
        {
            "outcome_cancelled": ("==", 1),
            "visible_before_cancel": ("==", 1),
            "seconds_after_cancel": ("<", 3.0),
            "gone_from_server": ("==", 1),
            "connection_reusable": ("==", 1),
        },
    )


def test_read_only_bloquea_escrituras_y_deja_leer(dbname, seed_client, record):
    d = open_driver(conn(database=dbname), PASSWORD, database=dbname, read_only=True)
    blocked = 0
    attempts = [
        "db.small.insertOne({v: 99})", "db.small.updateMany({}, {$set: {v: 0}})",
        "db.small.deleteMany({})", "db.small.drop()", "db.small.createIndex({v: 1})",
        "db.small.aggregate([{$out: 'copia'}])", "db.runCommand({drop: 'small'})",
        "db.small.renameCollection('otra')", "db.dropDatabase()",
    ]  # fmt: skip
    try:
        for text in attempts:
            with pytest.raises(StatementRejected):
                d.execute(Statement(text))
            blocked += 1
        reads = run(d, "db.small.find({v: {$lt: 3}}).sort({v: 1})").rows
        explain = run(d, "db.small.find({v: 1}).explain('executionStats')")
    finally:
        d.close()
    names = seed_client[dbname].list_collection_names()
    intact = seed_client[dbname]["small"].count_documents({}) == 10 and sorted(names) == [
        "big",
        "small",
    ]
    has_stats = "executionStats" in [c.name for c in explain.columns]
    record.check(
        "driver_mongo_read_only",
        {
            "blocked": blocked,
            "data_intact": int(intact),
            "reads_ok": int(reads == ((0, 0), (1, 1), (2, 2))),
            "explain_ok": int(has_stats),
        },
        {
            "blocked": ("==", len(attempts)),
            "data_intact": ("==", 1),
            "reads_ok": ("==", 1),
            "explain_ok": ("==", 1),
        },
    )


def test_escrituras_reales_sin_read_only(drv, seed_client, dbname, record):
    coll = seed_client[dbname]["w"]
    run(drv, "db.w.insertMany([{_id: 1, a: 1}, {_id: 2, a: 2}, {_id: 3, a: 3}])")
    upd = run(drv, "db.w.updateMany({a: {$gte: 2}}, {$set: {b: 'x'}})")
    run(drv, "db.w.createIndex({a: 1}, {unique: true})")
    snap = [t for t in drv.schema_snapshot().tables if t.name == "w"][0]
    dele = run(drv, "db.w.deleteOne({_id: 1})")
    after = coll.count_documents({})
    with pytest.raises(Exception, match="E11000"):
        run(drv, "db.w.insertOne({_id: 9, a: 2})")
    run(drv, "db.w.drop()")
    record.check(
        "driver_mongo_writes",
        {
            "updated": upd.rows[0][2],
            "deleted": dele.rows[0][1],
            "remaining": after,
            "index_in_snapshot": int([i.columns for i in snap.indexes] == [("a",)]),
            "dropped": int("w" not in seed_client[dbname].list_collection_names()),
        },
        {
            "updated": ("==", 2),
            "deleted": ("==", 1),
            "remaining": ("==", 2),
            "index_in_snapshot": ("==", 1),
            "dropped": ("==", 1),
        },
    )


def test_js_y_multi_sentencia_se_rechazan_antes_de_llegar_al_servidor(drv, record):
    attempts = [
        "db.small.find({$where: 'sleep(5000) || true'})",
        "db.small.aggregate([{$addFields: {x: {$function: {body: 'f', args: [], lang: 'js'}}}}])",
        "db.runCommand({eval: 'sleep(5000)'})",
        "db.small.find(); db.small.drop()",
        "db.small.find()\ndb.small.drop()",
    ]  # fmt: skip
    t0 = time.monotonic()
    rejected = 0
    for text in attempts:
        with pytest.raises(StatementRejected):
            drv.execute(Statement(text))
        rejected += 1
    elapsed = time.monotonic() - t0
    still = run(drv, "db.small.countDocuments()").rows
    record.check(
        "driver_mongo_rejects_js",
        {"rejected": rejected, "seconds": round(elapsed, 2), "data_intact": int(still == ((10,),))},
        {"rejected": ("==", len(attempts)), "seconds": ("<", 1.0), "data_intact": ("==", 1)},
    )


def test_contrasena_incorrecta_es_auth_sin_filtrarla(dbname, record):
    secret = "clave-incorrecta-xyz"  # noqa: S105
    with pytest.raises(ConnectError) as ei:
        open_driver(conn(database=dbname), secret, database=dbname)
    err = ei.value
    record.check(
        "driver_mongo_auth_failure",
        {
            "sqlstate_28000": int(err.sqlstate == "28000"),
            "code_18": int(err.code == 18),
            "password_leaked": int(secret in str(err) or secret in repr(err)),
        },
        {"sqlstate_28000": ("==", 1), "code_18": ("==", 1), "password_leaked": ("==", 0)},
    )


class Forwarder:
    """Túnel TCP local cortable: reenvía a MongoDB y puede soltar todas las conexiones."""

    def __init__(self, target_port: int) -> None:
        self.target = target_port
        self.listener = socket.socket()
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind((HOST, 0))
        self.listener.listen(16)
        self.port = self.listener.getsockname()[1]
        self.socks: list[socket.socket] = []
        self.up = True
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while self.up:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            upstream = socket.create_connection((HOST, self.target), timeout=5)
            self.socks += [client, upstream]
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(a: socket.socket, b: socket.socket) -> None:
        try:
            while data := a.recv(65536):
                b.sendall(data)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.close()
            except OSError:
                pass

    def cut(self) -> None:
        self.up = False
        for s in [self.listener, *self.socks]:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass


@pytest.mark.timeout(60)
def test_caida_del_tunel_y_reconexion(dbname, record):
    fwd = Forwarder(PORT)
    d = open_driver(conn(database=dbname), PASSWORD, (HOST, fwd.port), database=dbname)
    before = run(d, "db.small.countDocuments()").rows
    fwd.cut()
    t0 = time.monotonic()
    try:
        run(d, "db.small.find()")
        outcome = "completed"
    except ConnectionLost:
        outcome = "ConnectionLost"
    detect = time.monotonic() - t0
    alive = d.ping()
    try:
        run(d, "db.small.find()")
        again = "completed"
    except ConnectionLost:
        again = "ConnectionLost"
    d.close()
    fwd2 = Forwarder(PORT)
    d2 = open_driver(conn(database=dbname), PASSWORD, (HOST, fwd2.port), database=dbname)
    after = run(d2, "db.small.countDocuments()").rows
    d2.close()
    fwd2.cut()
    record.check(
        "driver_mongo_tunnel_loss",
        {
            "before_ok": int(before == ((10,),)),
            "lost_detected": int(outcome == "ConnectionLost"),
            "detect_seconds": round(detect, 2),
            "ping_false_after_loss": int(alive is False),
            "stays_lost": int(again == "ConnectionLost"),
            "reconnect_ok": int(after == ((10,),)),
        },
        {
            "before_ok": ("==", 1),
            "lost_detected": ("==", 1),
            "detect_seconds": ("<", 15.0),
            "ping_false_after_loss": ("==", 1),
            "stays_lost": ("==", 1),
            "reconnect_ok": ("==", 1),
        },
    )


def test_cancel_sin_operacion_y_cursor_cerrado_a_medias(drv, record):
    drv.cancel()
    cur = drv.execute(Statement("db.big.find().sort({_id: 1})"), fetch_size=100)
    cur.fetch()
    cur.close()
    ok = run(drv, "db.small.countDocuments()").rows == ((10,),)
    record.check("driver_mongo_close_midway", {"reusable": int(ok)}, {"reusable": ("==", 1)})
