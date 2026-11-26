# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Driver MongoDB sobre pymongo: intérprete propio (sin JavaScript), cursores paginados y killOp.
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from itertools import islice
from typing import Any

import pymongo
from bson.codec_options import DatetimeConversion
from pymongo import IndexModel, ReturnDocument
from pymongo import errors as mongo_errors
from tdb_contracts import (
    ChangeSet,
    Column,
    ColumnSchema,
    EditKind,
    Engine,
    IndexSchema,
    SchemaSnapshot,
    Statement,
    TableSchema,
)

from tdb_driver.base import LOST_PREFIX, Driver
from tdb_driver.cursor import DatabaseSwitch
from tdb_driver.ddl import mongo_ddl
from tdb_driver.edits import MongoStep, mongo_step
from tdb_driver.errors import (
    ConnectError,
    ConnectionLost,
    DriverError,
    EditError,
    InvalidDatabaseName,
    QueryCancelled,
    QueryError,
    StatementRejected,
)
from tdb_driver.mongo_rows import columns_for, doc_row, infer, joined_type, type_name
from tdb_driver.mongo_script import Plan, check_db_name, parse_script
from tdb_driver.schema import TableDetail, detail
from tdb_driver.tls import explain_mongo_closed, mongo_options

log = logging.getLogger("tdb_driver")

DEFAULT_DB = "test"
AUTH_SOURCE = "admin"
SAMPLE = 100
SAMPLE_TIMEOUT_MS = 10_000
CANCEL_TRIES = 15
CANCEL_WAIT = 0.1
CLOSE_WAIT = 1.0
AUTH_FAILED = 18
INTERRUPTED = frozenset({11601, 237})
SHUTDOWN = frozenset({11600, 91})
SQLSTATE_AUTH = "28000"
ILLEGAL_OPERATION = 20


def pairs(spec: Any) -> Any:
    """pymongo rechaza dicts en sort/hint/índices: documento a lista de pares."""
    return list(spec.items()) if isinstance(spec, dict) else spec


def _mapped(options: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in options.items():
        target = names.get(key, key)
        out[target] = pairs(value) if key in ("hint", "sort") else value
    return out


def _no_transactions(exc: BaseException) -> bool:
    return isinstance(exc, mongo_errors.OperationFailure) and (
        exc.code == ILLEGAL_OPERATION and "Transaction numbers" in str(exc)
    )


class _Client:
    """Envuelve MongoClient: close() no espera más de CLOSE_WAIT (endSessions bloquea sin red)."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def __getitem__(self, name: str) -> Any:
        return self._client[name]

    def close(self) -> None:
        worker = threading.Thread(target=self._client.close, name="tdb-mongo-close", daemon=True)
        worker.start()
        worker.join(CLOSE_WAIT)


class _MongoRaw:
    """Resultado paginado: un búfer con la primera página y el resto en el cursor pymongo."""

    prime = True
    grows = True
    database_switch: DatabaseSwitch | None = None

    def __init__(
        self,
        source: Iterator[dict[str, Any]] | None,
        closer: Callable[[], None] | None,
        fetch_size: int,
        *,
        rowcount: int | None = None,
        warnings: Sequence[str] = (),
        default_columns: tuple[str, ...] = ("_id",),
    ) -> None:
        self._source = source
        self._closer = closer
        self._closed = False
        try:
            self._buf: deque[dict[str, Any]] = deque(
                islice(source, fetch_size) if source is not None else ()
            )
        except BaseException:
            if closer is not None:
                closer()
            raise
        self.columns: tuple[Column, ...] = columns_for(list(self._buf), default_columns)
        self._names = list(c.name for c in self.columns)
        self._known = set(self._names)
        self.rowcount = rowcount
        self.warnings = tuple(warnings)

    def fetchmany(self, n: int) -> Sequence[Sequence[Any]]:
        docs: list[dict[str, Any]] = []
        while self._buf and len(docs) < n:
            docs.append(self._buf.popleft())
        if len(docs) < n and self._source is not None:
            fresh = list(islice(self._source, n - len(docs)))
            self._widen(fresh)
            docs.extend(fresh)
        return [doc_row(d, self._names) for d in docs]

    def _widen(self, docs: Sequence[dict[str, Any]]) -> None:
        """Añade al final las claves que aparecen después de la primera página."""
        known = self._known
        added: list[Column] = []
        for doc in docs:
            for key, val in doc.items():
                if key not in known:
                    known.add(key)
                    self._names.append(key)
                    added.append(Column(key, joined_type([type_name(val)])))
        if added:
            self.columns = (*self.columns, *added)

    def abandon(self) -> None:
        self._closed = True
        self._source = None

    def close(self, *, abort: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        if self._closer is not None:
            try:
                self._closer()
            except Exception:  # noqa: BLE001
                log.debug("fallo al cerrar el cursor de MongoDB", exc_info=True)


def _table(rows: Iterable[dict[str, Any]], fetch_size: int, **kw: Any) -> _MongoRaw:
    return _MongoRaw(iter(list(rows)), None, fetch_size, **kw)


def _one(
    doc: dict[str, Any],
    fetch_size: int,
    rowcount: int | None = None,
    warnings: Sequence[str] = (),
) -> _MongoRaw:
    return _table([doc], fetch_size, rowcount=rowcount, warnings=warnings)


def _write_warnings(res: Any) -> tuple[str, ...]:
    """`writeConcernError` de la respuesta de una escritura (si el servidor lo informó)."""
    raw = getattr(res, "raw_result", None)
    err = raw.get("writeConcernError") if isinstance(raw, dict) else None
    if not err:
        return ()
    detail = err.get("errmsg") if isinstance(err, dict) else None
    return (f"writeConcernError: {detail or err}",)


class MongoDriver(Driver):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self._tls is not None:
            mongo_options(self._tls)
        self._token: str | None = None
        self._version = "MongoDB"
        self._token_lock = threading.Lock()

    # ---- conexión ---------------------------------------------------------------------------

    def _default_factory(self, **kw: Any) -> Any:
        timeout_ms = max(1, int(kw["connect_timeout"] * 1000))
        password = kw["password"]
        creds: dict[str, Any] = {}
        auth_source = kw.get("auth_source")
        if password is not None:
            creds = {
                "username": kw["user"],
                "password": password,
                "authSource": auth_source or AUTH_SOURCE,
            }
        elif auth_source is not None:
            raise ConnectError("auth_source necesita contraseña: no se conectó sin credenciales")
        spec = kw.get("tls")
        tls_kw = mongo_options(spec) if spec is not None else {}
        client = pymongo.MongoClient(
            host=kw["host"],
            port=kw["port"],
            directConnection=True,
            serverSelectionTimeoutMS=timeout_ms,
            connectTimeoutMS=timeout_ms,
            socketTimeoutMS=None,
            retryReads=False,
            retryWrites=False,
            tz_aware=True,
            uuidRepresentation="standard",
            datetime_conversion=DatetimeConversion.DATETIME_AUTO,
            appname="tdb",
            **tls_kw,
            **creds,
        )
        try:
            client.admin.command("ping")
        except BaseException:
            client.close()
            raise
        return client

    def _after_connect(self, raw: Any) -> None:
        self._raw = raw = _Client(raw)
        try:
            version = raw.admin.command("buildInfo").get("version")
        except Exception:  # noqa: BLE001
            log.debug("no se pudo leer buildInfo", exc_info=True)
            version = None
        if version:
            self._version = f"MongoDB {version}"

    def _negotiated_tls(self, raw: Any) -> str | None:
        pool = getattr(getattr(raw, "options", None), "pool_options", None)
        ctx = getattr(pool, "_ssl_context", None if self._tls is None else True)
        if ctx is None or (pool is None and self._tls is None):
            return None
        return self._tls_label("TLS")

    def _translate_connect(self, exc: BaseException) -> ConnectError | None:
        tls_err = self._tls_error(exc)
        if tls_err is not None:
            return tls_err
        where = f"{self._host}:{self._port}"
        closed = explain_mongo_closed(exc, self._tls)
        if closed is not None:
            return ConnectError(f"no se pudo conectar a {where}: {closed}")
        if isinstance(exc, mongo_errors.OperationFailure):
            code = exc.code
            if code == AUTH_FAILED:
                return ConnectError(
                    self._scrub(f"autenticación fallida en {where}"),
                    code=code,
                    sqlstate=SQLSTATE_AUTH,
                )
            return ConnectError(self._scrub(f"no se pudo conectar a {where}: {_detail(exc)}"), code)
        if isinstance(exc, (mongo_errors.PyMongoError, OSError)):
            return ConnectError(self._scrub(f"no se pudo conectar a {where}: {_detail(exc)}"))
        return None

    # ---- errores ----------------------------------------------------------------------------

    def _translate_impl(self, exc: BaseException) -> DriverError | None:
        if isinstance(exc, mongo_errors.OperationFailure):
            code = exc.code
            msg = self._scrub(_detail(exc))
            if code in INTERRUPTED:
                return QueryCancelled(msg, code=code)
            if code in SHUTDOWN:
                return ConnectionLost(f"{LOST_PREFIX}{msg}")
            return QueryError(msg, code=code)
        if isinstance(exc, (mongo_errors.ConnectionFailure, mongo_errors.InvalidOperation)):
            return ConnectionLost(self._scrub(f"{LOST_PREFIX}{_detail(exc)}"))
        if isinstance(exc, mongo_errors.PyMongoError):
            return QueryError(self._scrub(_detail(exc)))
        from bson.errors import BSONError

        if isinstance(exc, BSONError):
            return QueryError(self._scrub(f"documento no codificable: {exc}"))
        return None

    # ---- ejecución --------------------------------------------------------------------------

    def _new_token(self) -> str:
        token = f"tdb-{uuid.uuid4().hex}"
        with self._token_lock:
            self._token = token
        return token

    def _open_raw(
        self, stmt: Statement, params: Sequence[Any] | None, fetch_size: int
    ) -> _MongoRaw:
        if params:
            raise DriverError("MongoDB no admite parámetros vinculados")
        plan = parse_script(stmt.text)
        if plan.write and self._read_only:
            raise StatementRejected(
                "la sesión es de solo lectura: se rechaza una escritura MongoDB"
            )
        handler = getattr(self, f"_op_{plan.op}", None)
        if handler is None:
            raise StatementRejected(f"operación no soportada: {plan.op}")
        return handler(plan, fetch_size, self._new_token())

    def _dbname(self, plan: Plan | None = None, database: str | None = None) -> str:
        return (plan.database if plan else None) or database or self._database or DEFAULT_DB

    def _db(self, plan: Plan) -> Any:
        return self._raw[self._dbname(plan)]

    def _coll(self, plan: Plan) -> Any:
        return self._db(plan)[plan.collection]

    def _op_use(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        self._database = check_db_name(plan.database or "")
        raw = _table([], fetch_size, default_columns=())
        raw.database_switch = DatabaseSwitch(self._database)
        return raw

    def _op_show_dbs(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return _table(self._databases(token), fetch_size, default_columns=("name",))

    def _op_show_collections(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        docs = self._collections(self._dbname(plan), token, only_collections=False)
        rows = [{"name": d["name"], "type": d.get("type", "")} for d in docs]
        return _table(rows, fetch_size, default_columns=("name", "type"))

    def _op_list_collection_names(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        docs = self._collections(self._dbname(plan), token, only_collections=False)
        return _table([{"name": d["name"]} for d in docs], fetch_size, default_columns=("name",))

    def _op_list_collection_infos(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        flt = plan.args["filter"]
        docs = self._collections(self._dbname(plan), token, only_collections=False, flt=flt)
        return _table(docs, fetch_size, default_columns=("name",))

    def _op_db_name(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return _one({"name": self._dbname(plan)}, fetch_size)

    def _op_find(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        s = plan.args
        kw: dict[str, Any] = {"batch_size": fetch_size, "comment": token}
        if s.get("sort"):
            kw["sort"] = pairs(s["sort"])
        for key, name in (("limit", "limit"), ("skip", "skip"), ("maxTimeMS", "max_time_ms")):
            if key in s:
                kw[name] = s[key]
        if "hint" in s:
            kw["hint"] = pairs(s["hint"])
        if "collation" in s:
            kw["collation"] = s["collation"]
        if "allowDiskUse" in s:
            kw["allow_disk_use"] = s["allowDiskUse"]
        cursor = self._coll(plan).find(s["filter"], s.get("projection") or None, **kw)
        return _MongoRaw(iter(cursor), cursor.close, fetch_size)

    def _aggregate_kwargs(self, options: dict[str, Any], fetch_size: int, token: str) -> dict:
        kw = _mapped(options, {})
        kw.update(batchSize=fetch_size, comment=token)
        return kw

    def _op_aggregate(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        kw = self._aggregate_kwargs(plan.args["options"], fetch_size, token)
        target = self._coll(plan) if plan.collection else self._db(plan)
        cursor = target.aggregate(plan.args["pipeline"], **kw)
        return _MongoRaw(iter(cursor), cursor.close, fetch_size)

    def _op_count_documents(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        kw = _mapped(plan.args["options"], {})
        n = self._coll(plan).count_documents(plan.args["filter"], comment=token, **kw)
        return _one({"n": int(n)}, fetch_size)

    def _op_estimated_count(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        n = self._coll(plan).estimated_document_count(comment=token, **plan.args["options"])
        return _one({"n": int(n)}, fetch_size)

    def _op_distinct(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        a = plan.args
        values = self._coll(plan).distinct(a["field"], a["filter"], comment=token, **a["options"])
        return _table(({a["field"]: v} for v in values), fetch_size, default_columns=(a["field"],))

    def _op_insert_one(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        kw = _mapped(
            plan.args["options"], {"bypassDocumentValidation": "bypass_document_validation"}
        )
        res = self._coll(plan).insert_one(plan.args["doc"], comment=token, **kw)
        return _one(
            {"acknowledged": bool(res.acknowledged), "insertedId": res.inserted_id},
            fetch_size,
            1,
            _write_warnings(res),
        )

    def _op_insert_many(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        kw = _mapped(
            plan.args["options"], {"bypassDocumentValidation": "bypass_document_validation"}
        )
        res = self._coll(plan).insert_many(plan.args["docs"], comment=token, **kw)
        ids = list(res.inserted_ids)
        doc = {
            "acknowledged": bool(res.acknowledged),
            "insertedCount": len(ids),
            "insertedIds": ids,
        }
        return _one(doc, fetch_size, len(ids), _write_warnings(res))

    _WRITE_NAMES = {
        "bypassDocumentValidation": "bypass_document_validation",
        "arrayFilters": "array_filters",
    }

    def _update_like(self, plan: Plan, method: str, body: str, fetch_size: int, token: str) -> Any:
        kw = _mapped(plan.args["options"], self._WRITE_NAMES)
        res = getattr(self._coll(plan), method)(
            plan.args["filter"], plan.args[body], comment=token, **kw
        )
        modified = int(res.modified_count or 0)
        upserted = res.upserted_id
        doc = {
            "acknowledged": bool(res.acknowledged),
            "matchedCount": int(res.matched_count),
            "modifiedCount": modified,
            "upsertedId": upserted,
        }
        return _one(
            doc,
            fetch_size,
            modified + (1 if upserted is not None else 0),
            _write_warnings(res),
        )

    def _op_update_one(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return self._update_like(plan, "update_one", "update", fetch_size, token)

    def _op_update_many(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return self._update_like(plan, "update_many", "update", fetch_size, token)

    def _op_replace_one(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return self._update_like(plan, "replace_one", "doc", fetch_size, token)

    def _delete_like(self, plan: Plan, method: str, fetch_size: int, token: str) -> _MongoRaw:
        kw = _mapped(plan.args["options"], {})
        res = getattr(self._coll(plan), method)(plan.args["filter"], comment=token, **kw)
        n = int(res.deleted_count)
        doc = {"acknowledged": bool(res.acknowledged), "deletedCount": n}
        return _one(doc, fetch_size, n, _write_warnings(res))

    def _op_delete_one(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return self._delete_like(plan, "delete_one", fetch_size, token)

    def _op_delete_many(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return self._delete_like(plan, "delete_many", fetch_size, token)

    def _find_and(self, plan: Plan, method: str, fetch_size: int, token: str) -> _MongoRaw:
        opts = dict(plan.args["options"])
        names = {"arrayFilters": "array_filters"}
        if method != "find_one_and_delete":
            new = opts.pop("returnNewDocument", False) or opts.pop("returnDocument", "") == "after"
            opts.pop("returnNewDocument", None)
            opts.pop("returnDocument", None)
            opts["return_document"] = ReturnDocument.AFTER if new else ReturnDocument.BEFORE
        kw = _mapped(opts, names)
        args = [plan.args["filter"]]
        if "update" in plan.args:
            args.append(plan.args["update"])
        doc = getattr(self._coll(plan), method)(*args, comment=token, **kw)
        return _table([doc] if doc else [], fetch_size, rowcount=1 if doc else 0)

    def _op_find_one_and_update(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return self._find_and(plan, "find_one_and_update", fetch_size, token)

    def _op_find_one_and_replace(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return self._find_and(plan, "find_one_and_replace", fetch_size, token)

    def _op_find_one_and_delete(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return self._find_and(plan, "find_one_and_delete", fetch_size, token)

    def _op_drop(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        res = self._db(plan).drop_collection(plan.collection, comment=token)
        return _one({"ok": bool(res.get("ok")) if isinstance(res, dict) else True}, fetch_size)

    def _op_create_index(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        name = self._coll(plan).create_index(
            pairs(plan.args["keys"]), comment=token, **plan.args["options"]
        )
        return _one({"name": name}, fetch_size)

    def _op_create_indexes(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        models = [IndexModel(pairs(k), **plan.args["options"]) for k in plan.args["specs"]]
        names = self._coll(plan).create_indexes(models, comment=token)
        return _table(({"name": n} for n in names), fetch_size, default_columns=("name",))

    def _op_drop_index(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        self._coll(plan).drop_index(pairs(plan.args["target"]), comment=token)
        return _one({"ok": True}, fetch_size)

    def _op_drop_indexes(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        self._coll(plan).drop_indexes(comment=token)
        return _one({"ok": True}, fetch_size)

    def _op_list_indexes(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        return _table(list(self._coll(plan).list_indexes(comment=token)), fetch_size)

    def _op_rename(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        self._coll(plan).rename(plan.args["to"], dropTarget=plan.args["dropTarget"], comment=token)
        return _one({"ok": True}, fetch_size)

    def _op_drop_database(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        self._raw.drop_database(self._dbname(plan), comment=token)
        return _one({"ok": True}, fetch_size)

    def _op_create_collection(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        self._db(plan).create_collection(plan.collection, comment=token, **plan.args["options"])
        return _one({"ok": True}, fetch_size)

    def _op_command(self, plan: Plan, fetch_size: int, token: str) -> _MongoRaw:
        cmd = dict(plan.args["cmd"])
        cmd.setdefault("comment", token)
        db = self._db(plan)
        res = db.command(cmd, codec_options=db.codec_options)
        return _one(res, fetch_size)

    # ---- cancelación ------------------------------------------------------------------------

    def _find_ops(self, token: str) -> list[Any]:
        stages = [
            {"$currentOp": {"allUsers": True, "idleCursors": False}},
            {
                "$match": {
                    "$or": [
                        {"command.comment": token},
                        {"cursor.originatingCommand.comment": token},
                    ]
                }
            },
        ]
        return [d["opid"] for d in self._raw.admin.aggregate(stages) if "opid" in d]

    def _send_cancel(self) -> None:
        token = self._token
        if token is None:
            return
        for _ in range(CANCEL_TRIES):
            ops = self._find_ops(token)
            if ops:
                for opid in ops:
                    self._raw.admin.command({"killOp": 1, "op": opid})
                return
            if self._busy == 0:
                return
            time.sleep(CANCEL_WAIT)

    # ---- metadatos --------------------------------------------------------------------------

    def _server_info(self) -> str:
        return self._version

    def _probe_version(self) -> str:
        return str(self._raw.admin.command("buildInfo")["version"])

    def _ping(self) -> None:
        self._raw.admin.command("ping")

    @property
    def _raw_in_transaction(self) -> bool:
        return False

    def _begin(self) -> None:
        raise DriverError("MongoDB no admite transacciones en tdb")

    def _apply(self, cs: ChangeSet) -> int:
        """Un cambio es atómico por sí solo; varios exigen transacción (conjunto de réplicas)."""
        steps = [mongo_step(change) for change in cs.changes]
        coll = self._raw[self._dbname(database=cs.database)][cs.table]
        if len(steps) == 1:
            self._edit_steps(coll, cs, steps, None)
            return 1
        with self._raw.start_session() as session, session.start_transaction():
            self._edit_steps(coll, cs, steps, session)
        return len(steps)

    def _edit_steps(self, coll: Any, cs: ChangeSet, steps: list[MongoStep], session: Any) -> None:
        total = len(steps)
        for index, (change, step) in enumerate(zip(cs.changes, steps, strict=True)):
            self._check_edit_cancel()
            try:
                if step.kind is EditKind.INSERT:
                    coll.insert_one(dict(step.values), session=session)
                    continue
                found = int(coll.count_documents(step.flt, limit=2, session=session))
                self._check_affected(found, index, total, change)
                if step.kind is EditKind.DELETE:
                    done = coll.delete_one(step.flt, session=session).deleted_count
                else:
                    done = coll.update_one(
                        step.flt, {"$set": step.values}, session=session
                    ).matched_count
                self._check_affected(done, index, total, change)
            except EditError:
                raise
            except BaseException as exc:
                if _no_transactions(exc):
                    raise QueryError(
                        "este MongoDB no admite transacciones (no es un conjunto de réplicas): "
                        "solo se puede aplicar un cambio a la vez; no se aplicó nada"
                    ) from None
                raise self._edit_error(exc, index, total, change) from None

    def begin(self) -> None:
        raise DriverError("MongoDB no admite transacciones en tdb")

    def commit(self) -> None:
        raise DriverError("MongoDB no admite transacciones en tdb")

    def rollback(self) -> None:
        raise DriverError("MongoDB no admite transacciones en tdb")

    def current_database(self) -> str | None:
        return self._database or DEFAULT_DB

    def _validate_database(self, name: object) -> str:
        name = super()._validate_database(name)
        try:
            return check_db_name(name)
        except ValueError:
            raise InvalidDatabaseName(f"nombre de base inválido: {name!r}") from None

    def _switch_database(self, name: str) -> None:
        return None

    def _meta_op(self, fn: Callable[[str], Any]) -> Any:
        with self._operation():
            self._release_active()
            token = self._new_token()
            return fn(token)

    def _databases(self, token: str) -> list[dict[str, Any]]:
        res = self._raw.admin.command("listDatabases", authorizedDatabases=True, comment=token)
        return sorted(res.get("databases", []), key=lambda d: d["name"])

    def _collections(
        self,
        db: str,
        token: str,
        *,
        only_collections: bool,
        flt: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        docs = self._raw[db].list_collections(
            filter=flt or None, authorizedCollections=True, comment=token
        )
        out = [d for d in docs if not d["name"].startswith("system.")]
        if only_collections:
            out = [d for d in out if d.get("type", "collection") == "collection"]
        return sorted(out, key=lambda d: d["name"])

    def list_databases(self) -> list[str]:
        return self._meta_op(lambda t: [str(d["name"]) for d in self._databases(t)])

    def list_tables(self, database: str | None = None) -> list[str]:
        db = self._dbname(None, database)
        return self._meta_op(
            lambda t: [d["name"] for d in self._collections(db, t, only_collections=True)]
        )

    def list_views(self, database: str | None = None) -> list[str]:
        db = self._dbname(None, database)
        return self._meta_op(
            lambda t: [
                d["name"]
                for d in self._collections(db, t, only_collections=False)
                if d.get("type") == "view"
            ]
        )

    def _sample(self, db: str, name: str, token: str) -> list[dict[str, Any]]:
        cursor = self._raw[db][name].find(
            {}, sort=[("_id", 1)], limit=SAMPLE, max_time_ms=SAMPLE_TIMEOUT_MS, comment=token
        )
        try:
            return list(cursor)
        finally:
            cursor.close()

    def describe(self, table: str, database: str | None = None) -> list[Column]:
        db = self._dbname(None, database)

        def run(token: str) -> list[Column]:
            known = {d["name"] for d in self._collections(db, token, only_collections=False)}
            if table not in known:
                raise QueryError(f"la colección {table!r} no existe en {db!r}")
            names, types, _ = infer(self._sample(db, table, token))
            if not names:
                return [Column("_id", "objectId")]
            return [Column(n, joined_type(types[n])) for n in names]

        return self._meta_op(run)

    def _collection_schema(
        self, db: str, name: str, token: str, *, indexes: bool = True
    ) -> TableSchema:
        """Campos por muestreo acotado (SAMPLE documentos) y los índices de una colección."""
        names, types, present = infer(self._sample(db, name, token))
        names = sorted(names, key=lambda n: (n != "_id", n))
        total = present["__total__"]
        cols = tuple(
            ColumnSchema(n, joined_type(types[n]), n != "_id" and present.get(n, 0) < total)
            for n in names
        ) or (ColumnSchema("_id", "objectId", False),)
        found = []
        if indexes:
            for iname, spec in sorted(self._raw[db][name].index_information().items()):
                keys = tuple(str(k) for k, _ in spec.get("key", ()))
                if iname != "_id_" and keys:
                    found.append(IndexSchema(iname, keys, bool(spec.get("unique", False))))
        return TableSchema(name, cols, ("_id",), tuple(found), ())

    def _collection_info(self, table: str, database: str | None, token: str) -> tuple[str, Any]:
        db = self._dbname(None, database)
        check_db_name(db)
        docs = self._collections(db, token, only_collections=False, flt={"name": table})
        if not docs:
            raise QueryError(f"la colección {table!r} no existe en {db!r}")
        return db, docs[0]

    def _table_detail(self, table: str, database: str | None) -> tuple[str, TableDetail]:
        token = self._new_token()
        db, info = self._collection_info(table, database, token)
        is_view = info.get("type", "collection") == "view"
        schema = self._collection_schema(db, table, token, indexes=not is_view)
        return db, detail(schema, "view" if is_view else "collection")

    def _table_ddl(self, table: str, database: str | None) -> str:
        token = self._new_token()
        db, info = self._collection_info(table, database, token)
        kind = info.get("type", "collection")
        indexes = [] if kind == "view" else list(self._raw[db][table].list_indexes(comment=token))
        return mongo_ddl(db, table, kind, info.get("options"), indexes)

    def _check_table_args(self, table: str, database: str | None) -> None:
        super()._check_table_args(table, database)
        if database is not None:
            check_db_name(database)

    def _snapshot(self, database: str | None) -> SchemaSnapshot:
        db = self._dbname(None, database)
        token = self._new_token()
        if db not in {d["name"] for d in self._databases(token)}:
            raise QueryError(f"la base {db!r} no existe o no es visible")
        tables = []
        for info in self._collections(db, token, only_collections=True):
            if self._cancel_requested:
                raise QueryCancelled("consulta cancelada")
            tables.append(self._collection_schema(db, info["name"], token))
        return SchemaSnapshot(Engine.MONGODB, db, tuple(tables))


def _detail(exc: BaseException) -> str:
    details = getattr(exc, "details", None)
    if isinstance(details, dict):
        write_errors = details.get("writeErrors")
        if write_errors and isinstance(write_errors[0], dict) and write_errors[0].get("errmsg"):
            return str(write_errors[0]["errmsg"])
        if details.get("errmsg"):
            return str(details["errmsg"])
    return str(exc)
