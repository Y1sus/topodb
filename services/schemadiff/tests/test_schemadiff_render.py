# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: render_text (texto exacto), summarize y un snapshot grande.
import time

import pytest
from schemadiff_support import col, fk, idx, snap, table
from tdb_contracts import ChangeKind, Engine
from tdb_schemadiff import diff_snapshots, render_text, summarize


def _pair():
    a = snap(
        table("only_dev", [col("id")]),
        table(
            "orders",
            [col("id", nullable=False), col("total", "int", False), col("old")],
            pk=["id"],
            indexes=[idx("idx_total", ["total"]), idx("idx_a", ["id"], True)],
            fks=[fk("fk_u", ["id"], "users", ["id"], "CASCADE")],
        ),
    )
    b = snap(
        table(
            "orders",
            [col("id", nullable=False), col("total", "bigint", True), col("new", "text")],
            pk=["id", "new"],
            indexes=[idx("idx_total", ["total", "id"]), idx("idx_b", ["id"], True)],
            fks=[],
        ),
        table("only_prod", [col("id")]),
    )
    return a, b


GOLDEN = """\
Esquema dev vs prod (mysql): 9 diferencias en 3 tablas.

tabla only_dev
  tabla completa: solo en dev

tabla only_prod
  tabla completa: solo en prod

tabla orders
  columna old: solo en dev int NULL
  columna new: solo en prod text NULL
  columna total: cambiada
    dev:  int NOT NULL
    prod: bigint NULL
  clave primaria: cambiada
    dev:  (id)
    prod: (id, new)
  índice idx_a: renombrado a idx_b en prod (definición idéntica)
  índice idx_total: cambiado
    dev:  (total)
    prod: (total, id)
  clave foránea fk_u: solo en dev (id) -> users(id) ON DELETE CASCADE ON UPDATE NO ACTION"""


def test_render_golden():
    a, b = _pair()
    d = diff_snapshots(a, b, left_label="dev", right_label="prod")
    assert render_text(d) == GOLDEN


def test_render_sin_cambios():
    a, _ = _pair()
    d = diff_snapshots(a, a, left_label="dev", right_label="prod")
    assert render_text(d) == "Sin diferencias entre dev y prod (mysql)."


def test_render_singular():
    d = diff_snapshots(snap(table("t")), snap(), left_label="a", right_label="b")
    assert (
        render_text(d) == "Esquema a vs b (mysql): 1 diferencia en 1 tabla.\n\n"
        "tabla t\n  tabla completa: solo en a"
    )


def test_render_max_changes():
    a, b = _pair()
    d = diff_snapshots(a, b, left_label="dev", right_label="prod")
    out = render_text(d, max_changes=2)
    assert out.splitlines()[0].startswith("Esquema dev vs prod (mysql): 9 diferencias")
    assert "tabla orders" not in out
    assert out.endswith("... y 7 cambios más sin mostrar")
    assert render_text(d, max_changes=8).endswith("... y 1 cambio más sin mostrar")
    assert render_text(d, max_changes=9) == GOLDEN == render_text(d, max_changes=100)
    assert render_text(d, max_changes=0).endswith("... y 9 cambios más sin mostrar")


def test_render_max_changes_negativo():
    a, b = _pair()
    with pytest.raises(ValueError, match="negativo"):
        render_text(diff_snapshots(a, b), max_changes=-1)


def test_summarize():
    a, b = _pair()
    s = summarize(diff_snapshots(a, b))
    assert list(s) == [k.value for k in ChangeKind]
    assert s["table_only_left"] == s["table_only_right"] == 1
    assert s["column_only_left"] == s["column_only_right"] == s["column_changed"] == 1
    assert s["primary_key_changed"] == 1
    assert s["index_changed"] == 2
    assert s["foreign_key_only_left"] == 1
    assert sum(s.values()) == 9
    assert sum(summarize(diff_snapshots(a, a)).values()) == 0


def _big(engine, n=200, shift=False):
    tables = []
    for i in range(n):
        cols = [col(f"c{j}", "int(11)" if j % 2 else "varchar(50)", j % 3 == 0) for j in range(8)]
        if shift and i % 20 == 0:
            cols[3] = col("c3", "bigint", True)
        tables.append(
            table(
                f"t{i}",
                cols,
                pk=["c0"],
                indexes=[idx(f"i{i}", ["c1", "c2"])],
                fks=[fk(f"f{i}", ["c4"], f"t{(i + 1) % n}", ["c0"], "RESTRICT")],
            )
        )
    return snap(*tables, engine=engine)


def test_snapshot_200_tablas_rapido_y_correcto():
    a, b = _big(Engine.MYSQL), _big(Engine.MYSQL, shift=True)
    t0 = time.perf_counter()
    d = diff_snapshots(a, b)
    assert time.perf_counter() - t0 < 1.0
    assert len(d.changes) == 10
    assert {c.kind for c in d.changes} == {ChangeKind.COLUMN_CHANGED}
    assert diff_snapshots(a, a).changes == ()
