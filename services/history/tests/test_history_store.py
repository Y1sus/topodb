# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de HistoryStore: registro, filtros, orden, paginación, retención, permisos y corrupción.
import os
import stat
import threading
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from history_support import clock, make
from tdb_contracts import Action, HistoryOutcome, Risk, StatementKind
from tdb_history import HistoryError, HistoryStore, default_path


@pytest.fixture
def store(tmp_path):
    with HistoryStore(tmp_path / "d" / "h.sqlite", clock=clock) as s:
        yield s


def test_record_y_get_ida_y_vuelta(store):
    e = make(
        text="DELETE FROM users WHERE id = 1",
        kind=StatementKind.DELETE,
        outcome=HistoryOutcome.FAILED,
        action=Action.CONFIRM,
        risks=(Risk.WRITE, Risk.DDL),
        tables=("db.users", "ñandú"),
        confirmed=True,
        rows_affected=3,
        elapsed=0.25,
        error="boom",
    )
    i = store.record(e)
    got = store.get(i)
    assert got is not None and got.id == i
    assert got == replace(e, id=i)
    assert got.redacted is False
    assert store.get(i + 100) is None


def test_ids_crecientes(store):
    ids = [store.record(make(text=f"SELECT {i}")) for i in range(5)]
    assert ids == sorted(ids) and len(set(ids)) == 5


def test_record_rechaza_tipo_ajeno(store):
    with pytest.raises(TypeError):
        store.record({"text": "x"})


def test_record_texto_raro_no_lanza(store):
    for t in ["\ud800 x", "ünï ✓ 日本語", "a\x00b", "x" * 200_000, "'", "\\", "\n\r\t"]:
        i = store.record(make(text=t, error=t))
        assert store.get(i) is not None


def test_nul_o_surrogado_no_marca_redactado(store):
    i = store.record(make(text="a\x00b \ud800"))
    assert not store.get(i).redacted


def test_bandera_redacted_y_or_con_entrada(store):
    i = store.record(make(text="ALTER USER x IDENTIFIED BY 'CANARY1'"))
    got = store.get(i)
    assert got.redacted and "CANARY" not in got.text
    j = store.record(make(text="SELECT 1", redacted=True))
    assert store.get(j).redacted
    k = store.record(make(text="SELECT 1"))
    assert not store.get(k).redacted


def test_error_se_redacta(store):
    i = store.record(
        make(
            text="ALTER USER x IDENTIFIED BY 'CANARY-pw1'",
            error="syntax near 'IDENTIFIED BY 'CANARY-pw1'' at line 1",
        )
    )
    assert "CANARY" not in store.get(i).error


def test_filtros(store):
    rows = [
        make(connection_id="a", environment="local", kind=StatementKind.SELECT),
        make(connection_id="b", environment="production", outcome=HistoryOutcome.BLOCKED),
        make(connection_id="a", environment="production", outcome=HistoryOutcome.FAILED),
        make(connection_id="c", environment="develop", kind=StatementKind.DDL),
    ]
    for r in rows:
        store.record(r)
    assert store.count() == 4
    assert store.count(connection_id="a") == 2
    assert store.count(environment="production") == 2
    assert store.count(outcome=HistoryOutcome.BLOCKED) == 1
    assert store.count(kind=StatementKind.DDL) == 1
    assert store.count(connection_id="a", environment="production") == 1
    assert len(store.search(environment="production")) == 2
    assert store.search(connection_id="zzz") == []
    assert [e.connection_id for e in store.search(outcome=HistoryOutcome.FAILED)] == ["a"]


def test_orden_reciente_primero_y_desempate(store):
    store.record(make(ts="2026-05-01T00:00:00Z", text="viejo"))
    store.record(make(ts="2026-05-03T00:00:00Z", text="nuevo"))
    store.record(make(ts="2026-05-03T00:00:00Z", text="nuevo2"))
    store.record(make(ts="2026-05-02T00:00:00Z", text="medio"))
    assert [e.text for e in store.search()] == ["nuevo2", "nuevo", "medio", "viejo"]


def test_orden_con_fracciones_de_segundo(store):
    store.record(make(ts="2026-05-01T10:00:00Z", text="a"))
    store.record(make(ts="2026-05-01T10:00:00.5Z", text="b"))
    store.record(make(ts="2026-05-01T10:00:00.25Z", text="c"))
    store.record(make(ts="2026-05-01T09:59:59.999999Z", text="d"))
    assert [e.text for e in store.search()] == ["b", "c", "a", "d"]
    got = store.search(since="2026-05-01T10:00:00Z", until="2026-05-01T10:00:00.3Z")
    assert sorted(e.text for e in got) == ["a", "c"]


def test_since_until_inclusivos(store):
    for d in (1, 2, 3, 4):
        store.record(make(ts=f"2026-05-0{d}T00:00:00Z", text=f"d{d}"))
    got = store.search(since="2026-05-02T00:00:00Z", until="2026-05-03T00:00:00Z")
    assert [e.text for e in got] == ["d3", "d2"]
    assert store.count(since="2026-05-04T00:00:00Z") == 1
    assert store.count(until="2026-05-01T00:00:00Z") == 1


@pytest.mark.parametrize("bad", ["ayer", "2026-05-01", "2026-05-01T00:00:00", "", "x' OR 1=1 --"])
def test_since_invalido(store, bad):
    with pytest.raises(ValueError):
        store.search(since=bad)
    with pytest.raises(ValueError):
        store.count(until=bad)


def test_paginacion(store):
    for i in range(25):
        store.record(make(ts=f"2026-05-10T00:00:{i:02d}Z", text=f"s{i}"))
    p1 = store.search(limit=10)
    p2 = store.search(limit=10, offset=10)
    p3 = store.search(limit=10, offset=20)
    assert [e.text for e in p1] == [f"s{i}" for i in range(24, 14, -1)]
    assert len(p2) == 10 and len(p3) == 5
    assert len({e.id for e in p1 + p2 + p3}) == 25
    assert store.search(limit=0) == []
    assert store.search(offset=99) == []
    with pytest.raises(ValueError):
        store.search(limit=-1)


def test_count_coincide_con_search(store):
    for i in range(30):
        store.record(make(environment="a" if i % 3 else "b", text=f"select {i}"))
    assert store.count(environment="a") == len(store.search(environment="a", limit=1000))
    assert store.count("select", environment="b") == 10


def test_clear(store):
    for i in range(12):
        store.record(make(text=f"SELECT {i}"))
    assert store.clear() == 12
    assert store.count() == 0 and store.search("select") == []
    store.record(make(text="SELECT otra"))
    assert store.count() == 1 and len(store.search("otra")) == 1


def test_retencion_por_dias_con_reloj_inyectado(tmp_path):
    now = [datetime(2026, 6, 1, tzinfo=UTC)]
    with HistoryStore(tmp_path / "h.sqlite", retention_days=10, clock=lambda: now[0]) as s:
        s.record(make(ts="2026-05-01T00:00:00Z", text="viejo"))
        s.record(make(ts="2026-05-25T00:00:00Z", text="medio"))
        s.record(make(ts="2026-05-31T00:00:00Z", text="nuevo"))
        assert s.count() == 3
        assert s.prune() == 1
        assert [e.text for e in s.search()] == ["nuevo", "medio"]
        now[0] = datetime(2026, 6, 5, tzinfo=UTC)
        assert s.prune() == 1
        assert [e.text for e in s.search()] == ["nuevo"]
        assert s.search("medio") == [] and s.prune() == 0


def test_retencion_borde_exacto(tmp_path):
    now = datetime(2026, 6, 1, tzinfo=UTC)
    with HistoryStore(tmp_path / "h.sqlite", retention_days=10, clock=lambda: now) as s:
        s.record(make(ts="2026-05-22T00:00:00Z", text="justo"))
        s.record(make(ts="2026-05-21T23:59:59Z", text="pasado"))
        s.prune()
        assert [e.text for e in s.search()] == ["justo"]


def test_retencion_por_maximo(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite", max_entries=5, clock=clock) as s:
        for i in range(8):
            s.record(make(ts=f"2026-05-10T00:00:{i:02d}Z", text=f"s{i}"))
        assert s.count() == 8
        assert s.prune() == 3
        assert [e.text for e in s.search()] == ["s7", "s6", "s5", "s4", "s3"]
        assert s.search("s0") == []


def test_prune_automatico_cada_500(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite", max_entries=100, clock=clock) as s:
        for i in range(600):
            s.record(make(text=f"s{i}"))
        assert s.count() == 100 + (600 - 500)


def test_prune_al_abrir(tmp_path):
    p = tmp_path / "h.sqlite"
    with HistoryStore(p, max_entries=0, clock=clock) as s:
        for i in range(10):
            s.record(make(text=f"s{i}"))
    with HistoryStore(p, max_entries=4, clock=clock) as s:
        assert s.count() == 4


def test_sin_limites_con_cero(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite", retention_days=0, max_entries=0, clock=clock) as s:
        s.record(make(ts="2000-01-01T00:00:00Z"))
        assert s.prune() == 0 and s.count() == 1


def test_parametros_invalidos(tmp_path):
    with pytest.raises(ValueError):
        HistoryStore(tmp_path / "h.sqlite", retention_days=-1)


def test_permisos(tmp_path):
    p = tmp_path / "datos" / "h.sqlite"
    with HistoryStore(p, clock=clock) as s:
        for i in range(3):
            s.record(make(text=f"s{i}"))
        assert stat.S_IMODE(os.stat(p.parent).st_mode) == 0o700
        for suffix in ("", "-wal", "-shm"):
            f = p.with_name(p.name + suffix)
            assert f.exists(), suffix
            assert stat.S_IMODE(os.stat(f).st_mode) == 0o600, suffix


def test_permisos_con_umask_laxo(tmp_path):
    old = os.umask(0)
    try:
        p = tmp_path / "x" / "h.sqlite"
        with HistoryStore(p, clock=clock) as s:
            s.record(make())
            assert stat.S_IMODE(os.stat(p.parent).st_mode) == 0o700
            assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    finally:
        os.umask(old)


def test_archivo_existente_con_permisos_laxos_se_aprieta(tmp_path):
    p = tmp_path / "h.sqlite"
    p.write_bytes(b"")
    os.chmod(p, 0o644)
    with HistoryStore(p, clock=clock) as s:
        s.record(make())
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600


def test_modo_wal_y_version(tmp_path):
    import sqlite3

    p = tmp_path / "h.sqlite"
    with HistoryStore(p, clock=clock) as s:
        s.record(make())
        c = sqlite3.connect(p)
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert c.execute("PRAGMA user_version").fetchone()[0] == 1
        c.close()
        # Se mira la conexión que escribe: 1 es NORMAL; FULL sincronizaría en cada registro.
        assert s._conn().execute("PRAGMA synchronous").fetchone()[0] == 1
        # Un checkpoint más frecuente multiplica los fsync; 0 dejaría crecer el WAL sin límite.
        assert s._conn().execute("PRAGMA wal_autocheckpoint").fetchone()[0] >= 1000


def test_esquema_futuro_no_se_toca(tmp_path):
    import sqlite3

    p = tmp_path / "h.sqlite"
    c = sqlite3.connect(p)
    c.execute("PRAGMA user_version = 99")
    c.execute("CREATE TABLE x(a)")
    c.commit()
    c.close()
    with pytest.raises(HistoryError):
        HistoryStore(p, clock=clock)
    assert not list(tmp_path.glob("*.corrupt-*"))


def test_corrupcion_archivo_basura(tmp_path):
    p = tmp_path / "h.sqlite"
    p.write_bytes(b"esto no es sqlite " * 100)
    with HistoryStore(p, clock=clock) as s:
        assert s.count() == 0
        s.record(make(text="nueva"))
        assert s.count() == 1
    moved = list(tmp_path.glob("h.sqlite.corrupt-*"))
    assert len(moved) == 1
    assert b"esto no es sqlite" in moved[0].read_bytes()
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600


def test_corrupcion_interior_se_detecta_al_abrir(tmp_path):
    p = tmp_path / "h.sqlite"
    with HistoryStore(p, clock=clock) as s:
        for i in range(300):
            s.record(make(text=f"registro numero {i} con texto de relleno " * 4))
    size = p.stat().st_size
    assert size > 40_000
    with open(p, "r+b") as fh:
        fh.seek(size // 2)
        fh.write(b"\xff" * 8192)
    with HistoryStore(p, clock=clock) as s:
        assert s.count() == 0
        s.record(make(text="nueva"))
        assert s.count() == 1
    assert len(list(tmp_path.glob("h.sqlite.corrupt-*"))) == 1


def test_corrupcion_repetida_no_pisa_respaldos(tmp_path):
    p = tmp_path / "h.sqlite"
    for _ in range(3):
        p.write_bytes(b"basura" * 500)
        HistoryStore(p, clock=clock).close()
    assert len(list(tmp_path.glob("h.sqlite.corrupt-*"))) == 3


def test_corrupcion_mueve_wal_obsoleto(tmp_path):
    p = tmp_path / "h.sqlite"
    p.write_bytes(b"basura" * 500)
    p.with_name("h.sqlite-wal").write_bytes(b"wal viejo" * 50)
    with HistoryStore(p, clock=clock) as s:
        s.record(make())
        assert s.count() == 1
    assert len(list(tmp_path.glob("h.sqlite.corrupt-*"))) >= 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignora permisos")
def test_archivo_ilegible_es_history_error_y_no_se_mueve(tmp_path):
    p = tmp_path / "h.sqlite"
    HistoryStore(p, clock=clock).close()
    os.chmod(p, 0)
    try:
        with pytest.raises(HistoryError):
            HistoryStore(p, clock=clock)
    finally:
        os.chmod(p, 0o600)
    assert not list(tmp_path.glob("*.corrupt-*"))


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignora permisos")
def test_directorio_sin_permiso_es_history_error(tmp_path):
    d = tmp_path / "cerrado"
    d.mkdir()
    os.chmod(d, 0o500)
    try:
        with pytest.raises(HistoryError):
            HistoryStore(d / "sub" / "h.sqlite", clock=clock)
    finally:
        os.chmod(d, 0o700)


def test_cierre_idempotente_y_uso_posterior(tmp_path):
    s = HistoryStore(tmp_path / "h.sqlite", clock=clock)
    s.record(make())
    s.close()
    s.close()
    with pytest.raises(HistoryError):
        s.record(make())
    with pytest.raises(HistoryError):
        s.search()


def test_context_manager_cierra(tmp_path):
    with HistoryStore(tmp_path / "h.sqlite", clock=clock) as s:
        s.record(make())
    with pytest.raises(HistoryError):
        s.count()


def test_reabrir_conserva(tmp_path):
    p = tmp_path / "h.sqlite"
    with HistoryStore(p, clock=clock) as s:
        ids = [s.record(make(text=f"s{i}")) for i in range(5)]
    with HistoryStore(p, clock=clock) as s:
        assert [e.id for e in s.search()] == ids[::-1]
        assert s.record(make(text="otra")) > ids[-1]


def test_concurrencia_8_hilos_200_registros(tmp_path):
    errors: list[BaseException] = []
    with HistoryStore(tmp_path / "h.sqlite", clock=clock, max_entries=0) as s:

        def work(n: int) -> None:
            try:
                for i in range(200):
                    s.record(make(connection_id=f"c{n}", text=f"select {n} {i}"))
                    if i % 50 == 0:
                        s.search("select", limit=5)
                        s.count(connection_id=f"c{n}")
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert not errors
        assert s.count() == 1600
        for n in range(8):
            assert s.count(connection_id=f"c{n}") == 200
        assert len({e.id for e in s.search(limit=2000)}) == 1600


def test_dos_instancias_mismo_archivo(tmp_path):
    p = tmp_path / "h.sqlite"
    with HistoryStore(p, clock=clock) as a, HistoryStore(p, clock=clock) as b:
        a.record(make(text="de a"))
        b.record(make(text="de b"))
        assert a.count() == 2 and b.count() == 2


class TestDefaultPath:
    def test_tdb_data_dir(self):
        assert str(default_path({"TDB_DATA_DIR": "/x/y"})) == "/x/y/history.sqlite"

    def test_xdg(self):
        assert str(default_path({"XDG_DATA_HOME": "/xdg"})) == "/xdg/tdb/history.sqlite"

    def test_prioridad(self):
        env = {"TDB_DATA_DIR": "/a", "XDG_DATA_HOME": "/b", "HOME": "/h"}
        assert str(default_path(env)) == "/a/history.sqlite"

    def test_home(self):
        assert str(default_path({"HOME": "/h"})) == "/h/.local/share/tdb/history.sqlite"

    def test_xdg_relativo_se_ignora(self):
        env = {"XDG_DATA_HOME": "rel", "HOME": "/h"}
        assert str(default_path(env)) == "/h/.local/share/tdb/history.sqlite"

    def test_vacios_se_ignoran(self):
        env = {"TDB_DATA_DIR": "", "XDG_DATA_HOME": "", "HOME": "/h"}
        assert str(default_path(env)) == "/h/.local/share/tdb/history.sqlite"

    def test_sin_argumento_usa_environ(self, monkeypatch, tmp_path):
        monkeypatch.setenv("TDB_DATA_DIR", str(tmp_path))
        assert default_path() == tmp_path / "history.sqlite"
        with HistoryStore(clock=clock) as s:
            assert s.path == tmp_path / "history.sqlite"
