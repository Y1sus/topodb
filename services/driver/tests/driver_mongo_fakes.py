# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Dobles de prueba de pymongo: cliente, base, colección y cursor falsos, sin red ni monitores.
from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

from bson.codec_options import CodecOptions
from pymongo import errors as mongo_errors

WAIT = 2.0
OPID = 77


class FakeCursor:
    def __init__(self, server: FakeMongoServer, docs: list[dict[str, Any]], batch: int) -> None:
        self.server = server
        self._docs = list(docs)
        self._pos = 0
        self.batch = batch
        self.closed = False
        server.cursors.append(self)

    def __iter__(self) -> FakeCursor:
        return self

    def __next__(self) -> dict[str, Any]:
        if self.server.fail_next is not None:
            raise self.server.fail_next
        if self.closed or self._pos >= len(self._docs):
            raise StopIteration
        if self._pos % max(self.batch, 1) == 0:
            self.server.round_trips += 1
        self.server.pulled = max(self.server.pulled, self._pos + 1)
        doc = self._docs[self._pos]
        self._pos += 1
        return doc

    def close(self) -> None:
        self.closed = True


class FakeCollection:
    def __init__(self, server: FakeMongoServer, db: str, name: str) -> None:
        self.server, self.db, self.name = server, db, name

    def _log(self, method: str, args: tuple, kwargs: dict) -> Any:
        self.server.calls.append((method, self.db, self.name, args, kwargs))
        err = self.server.errors.get(method)
        if err is not None:
            raise err
        return self.server.results.get(method)

    def find(self, *args: Any, **kwargs: Any) -> FakeCursor:
        self._log("find", args, kwargs)
        docs = self.server.docs.get((self.db, self.name), [])
        limit = kwargs.get("limit") or 0
        skip = kwargs.get("skip") or 0
        docs = docs[skip:]
        if limit:
            docs = docs[:limit]
        return FakeCursor(self.server, docs, kwargs.get("batch_size", 101))

    def aggregate(self, pipeline: list, **kwargs: Any) -> FakeCursor:
        self._log("aggregate", (pipeline,), kwargs)
        self.server.maybe_block(kwargs.get("comment"))
        return FakeCursor(self.server, self.server.docs.get((self.db, self.name), []), 101)

    def __getattr__(self, method: str) -> Any:
        if method.startswith("_"):
            raise AttributeError(method)

        def call(*args: Any, **kwargs: Any) -> Any:
            return self._log(method, args, kwargs)

        return call

    def index_information(self) -> dict[str, Any]:
        self._log("index_information", (), {})
        return self.server.indexes.get((self.db, self.name), {"_id_": {"key": [("_id", 1)]}})


class FakeDatabase:
    codec_options = CodecOptions(tz_aware=True)

    def __init__(self, server: FakeMongoServer, name: str) -> None:
        self.server, self.name = server, name

    def __getitem__(self, name: str) -> FakeCollection:
        return FakeCollection(self.server, self.name, name)

    def command(self, cmd: Any, **kwargs: Any) -> Any:
        key = cmd if isinstance(cmd, str) else next(iter(cmd))
        self.server.calls.append(("command", self.name, key, (cmd,), kwargs))
        err = self.server.errors.get(f"command:{key}")
        if err is not None:
            raise err
        if key == "killOp":
            self.server.kill(cmd["op"])
            return {"ok": 1.0}
        if key == "listDatabases":
            return {
                "databases": [{"name": n, "sizeOnDisk": 1, "empty": False} for n in self.server.dbs]
            }
        if key == "buildInfo":
            return {"version": "8.0.0"}
        return self.server.commands.get(key, {"ok": 1.0})

    def aggregate(self, stages: list, **kwargs: Any) -> list[dict[str, Any]]:
        self.server.calls.append(("db.aggregate", self.name, None, (stages,), kwargs))
        if "$currentOp" in stages[0]:
            token = stages[1]["$match"]["$or"][0]["command.comment"]
            active = self.server.active
            return [{"opid": OPID}] if active and active["comment"] == token else []
        return []

    def list_collections(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.server.calls.append(("list_collections", self.name, None, (), kwargs))
        flt = kwargs.get("filter") or {}
        out = list(self.server.collections.get(self.name, []))
        return [c for c in out if all(c.get(k) == v for k, v in flt.items())]

    def drop_collection(self, name: str, **kwargs: Any) -> dict[str, Any]:
        self.server.calls.append(("drop_collection", self.name, name, (), kwargs))
        return {"ok": 1.0}

    def create_collection(self, name: str, **kwargs: Any) -> Any:
        self.server.calls.append(("create_collection", self.name, name, (), kwargs))
        return FakeCollection(self.server, self.name, name)


class FakeSession:
    def __init__(self, server: FakeMongoServer) -> None:
        self.server = server

    def __enter__(self) -> FakeSession:
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def start_transaction(self) -> Any:
        server = self.server
        server.calls.append(("tx_start", "", None, (), {}))

        class _Tx:
            def __enter__(self) -> None:
                return None

            def __exit__(self, kind: Any, *rest: Any) -> None:
                server.calls.append(("tx_abort" if kind else "tx_commit", "", None, (), {}))

        return _Tx()


class FakeMongoClient:
    def __init__(self, server: FakeMongoServer) -> None:
        self.server = server
        self.closed = False

    def start_session(self) -> FakeSession:
        return FakeSession(self.server)

    @property
    def admin(self) -> FakeDatabase:
        return FakeDatabase(self.server, "admin")

    def __getitem__(self, name: str) -> FakeDatabase:
        return FakeDatabase(self.server, name)

    def drop_database(self, name: str, **kwargs: Any) -> None:
        self.server.calls.append(("drop_database", name, None, (), kwargs))

    def close(self) -> None:
        self.closed = True


class FakeMongoServer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any, tuple, dict]] = []
        self.docs: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.results: dict[str, Any] = {}
        self.errors: dict[str, BaseException] = {}
        self.commands: dict[str, Any] = {}
        self.dbs: list[str] = ["admin", "app"]
        self.collections: dict[str, list[dict[str, Any]]] = {}
        self.indexes: dict[tuple[str, str], dict[str, Any]] = {}
        self.cursors: list[FakeCursor] = []
        self.connect_kwargs: list[dict[str, Any]] = []
        self.connect_error: BaseException | None = None
        self.clients: list[FakeMongoClient] = []
        self.round_trips = 0
        self.fail_next: BaseException | None = None
        self.pulled = 0
        self.block = False
        self.active: dict[str, Any] | None = None
        self.started = threading.Event()
        self.released = threading.Event()
        self.killed: list[Any] = []

    def connect(self, **kwargs: Any) -> FakeMongoClient:
        self.connect_kwargs.append(kwargs)
        if self.connect_error is not None:
            raise self.connect_error
        client = FakeMongoClient(self)
        self.clients.append(client)
        return client

    def maybe_block(self, comment: str | None) -> None:
        if not self.block:
            return
        self.active = {"comment": comment}
        self.started.set()
        self.released.wait(WAIT)
        self.active = None
        if self.killed:
            raise mongo_errors.OperationFailure(
                "operation was interrupted", 11601, {"errmsg": "interrupted"}
            )

    def kill(self, opid: Any) -> None:
        self.killed.append(opid)
        self.released.set()

    def names(self, method: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == method]

    def writes(self) -> list[tuple]:
        reads = {"find", "aggregate", "count_documents", "estimated_document_count", "distinct"}
        reads |= {"index_information", "list_indexes", "list_collections", "db.aggregate"}
        safe = {"ping", "buildInfo", "listDatabases", "explain", "collStats", "dbStats", "hello"}
        return [
            c for c in self.calls if c[0] not in reads and not (c[0] == "command" and c[2] in safe)
        ]


def result(**kwargs: Any) -> SimpleNamespace:
    return SimpleNamespace(acknowledged=True, **kwargs)
