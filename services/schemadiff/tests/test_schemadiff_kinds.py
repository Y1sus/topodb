# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: cada ChangeKind con casos mínimos, motores, ignores y determinismo.
import random

import pytest
from schemadiff_support import col, fk, idx, kinds, snap, table
from tdb_contracts import ChangeKind, Engine
from tdb_schemadiff import SchemaDiffError, diff_snapshots, is_rename

K = ChangeKind


def test_identico_sin_cambios():
    a = snap(table("t", [col("id"), col("x", "text")], pk=["id"], indexes=[idx("i", ["x"])]))
    d = diff_snapshots(a, a)
    assert d.changes == ()
    assert (d.left, d.right, d.engine) == ("izquierda", "derecha", Engine.MYSQL)


def test_etiquetas():
    d = diff_snapshots(snap(), snap(), left_label="dev", right_label="prod")
    assert (d.left, d.right) == ("dev", "prod")


def test_tabla_solo_izquierda_y_derecha():
    d = diff_snapshots(snap(table("a", [col("id")])), snap(table("b", [col("id")])))
    assert kinds(d) == [("table_only_left", "a", None), ("table_only_right", "b", None)]


def test_tablas_nombre_exacto_sensible_a_mayusculas():
    d = diff_snapshots(snap(table("Users", [col("id")])), snap(table("users", [col("id")])))
    assert kinds(d) == [("table_only_left", "Users", None), ("table_only_right", "users", None)]


def test_columna_solo_izquierda_y_derecha():
    a = snap(table("t", [col("id"), col("a", "varchar(10)", False, "'x'")]))
    b = snap(table("t", [col("id"), col("b")]))
    d = diff_snapshots(a, b)
    assert kinds(d) == [("column_only_left", "t", "a"), ("column_only_right", "t", "b")]
    assert d.changes[0].left == "varchar(10) NOT NULL DEFAULT 'x'" and d.changes[0].right is None
    assert d.changes[1].right == "int NULL" and d.changes[1].left is None


def test_columna_cambiada_solo_lo_que_difiere():
    a = snap(table("t", [col("x", "int", False)]))
    b = snap(table("t", [col("x", "bigint", True)]))
    c = diff_snapshots(a, b).changes[0]
    assert (c.kind, c.left, c.right) == (K.COLUMN_CHANGED, "int NOT NULL", "bigint NULL")


@pytest.mark.parametrize(
    ("a", "b", "left", "right"),
    [
        (col("x", "int"), col("x", "bigint"), "int", "bigint"),
        (col("x", nullable=False), col("x", nullable=True), "NOT NULL", "NULL"),
        (col("x", default="1"), col("x", default="2"), "DEFAULT 1", "DEFAULT 2"),
        (col("x", default="1"), col("x"), "DEFAULT 1", "sin default"),
        (col("x", extra="auto_increment"), col("x"), "auto_increment", "sin extra"),
    ],
)
def test_columna_cambiada_cada_atributo(a, b, left, right):
    c = diff_snapshots(snap(table("t", [a])), snap(table("t", [b]))).changes[0]
    assert (c.kind, c.name, c.left, c.right) == (K.COLUMN_CHANGED, "x", left, right)


def test_clave_primaria_orden_importa():
    cols = [col("a"), col("b")]
    d = diff_snapshots(snap(table("t", cols, pk=["a", "b"])), snap(table("t", cols, pk=["b", "a"])))
    c = d.changes[0]
    assert (c.kind, c.name, c.left, c.right) == (K.PRIMARY_KEY_CHANGED, None, "(a, b)", "(b, a)")


def test_clave_primaria_agregada():
    c = diff_snapshots(
        snap(table("t", [col("a")])), snap(table("t", [col("a")], pk=["a"]))
    ).changes[0]
    assert (c.kind, c.left, c.right) == (K.PRIMARY_KEY_CHANGED, "(ninguna)", "(a)")


def test_indices_solo_y_cambiado():
    cols = [col("a"), col("b")]
    a = snap(table("t", cols, indexes=[idx("l", ["a"]), idx("c", ["a", "b"])]))
    b = snap(table("t", cols, indexes=[idx("r", ["b"]), idx("c", ["b", "a"])]))
    d = diff_snapshots(a, b)
    assert kinds(d) == [
        ("index_only_left", "t", "l"),
        ("index_only_right", "t", "r"),
        ("index_changed", "t", "c"),
    ]
    assert (d.changes[2].left, d.changes[2].right) == ("(a, b)", "(b, a)")
    assert d.changes[0].left == "(a)" and d.changes[1].right == "(b)"


def test_indice_unicidad_cambia():
    cols = [col("a")]
    d = diff_snapshots(
        snap(table("t", cols, indexes=[idx("i", ["a"], True)])),
        snap(table("t", cols, indexes=[idx("i", ["a"], False)])),
    )
    assert (d.changes[0].left, d.changes[0].right) == ("(a) UNIQUE", "(a)")


def test_indice_renombrado_un_solo_cambio():
    cols = [col("a")]
    d = diff_snapshots(
        snap(table("t", cols, indexes=[idx("viejo", ["a"], True)])),
        snap(table("t", cols, indexes=[idx("nuevo", ["a"], True)])),
    )
    c = d.changes[0]
    assert len(d.changes) == 1
    assert (c.kind, c.name, c.left, c.right) == (K.INDEX_CHANGED, "viejo", "viejo", "nuevo")
    assert is_rename(c)


def test_indice_equivalente_no_se_empareja_si_difiere_unicidad_o_orden():
    cols = [col("a"), col("b")]
    d = diff_snapshots(
        snap(table("t", cols, indexes=[idx("x", ["a", "b"]), idx("y", ["a"], True)])),
        snap(table("t", cols, indexes=[idx("p", ["b", "a"]), idx("q", ["a"])])),
    )
    assert len(d.changes) == 4
    assert {c.kind for c in d.changes} == {K.INDEX_ONLY_LEFT, K.INDEX_ONLY_RIGHT}


def test_renombrados_multiples_se_emparejan_por_orden_de_nombre():
    cols = [col("a")]
    a = snap(table("t", cols, indexes=[idx("b2", ["a"]), idx("a1", ["a"])]))
    b = snap(table("t", cols, indexes=[idx("y", ["a"]), idx("x", ["a"]), idx("z", ["a"])]))
    d = diff_snapshots(a, b)
    assert [(c.kind.value, c.left, c.right) for c in d.changes] == [
        ("index_only_right", None, "(a)"),
        ("index_changed", "a1", "x"),
        ("index_changed", "b2", "y"),
    ]


def test_fk_solo_y_cambiado_y_renombrado():
    cols = [col("a")]
    f1 = fk("f1", ["a"], "p", ["id"], "CASCADE")
    a = snap(
        table("t", cols, fks=[f1, fk("f2", ["a"], "p", ["id"]), fk("solo", ["a"], "q", ["id"])])
    )
    b = snap(
        table(
            "t",
            cols,
            fks=[
                fk("f1", ["a"], "p", ["id"], "SET NULL"),
                fk("f2_nueva", ["a"], "p", ["id"]),
                fk("otra", ["a"], "r", ["id"]),
            ],
        )
    )
    d = diff_snapshots(a, b)
    assert kinds(d) == [
        ("foreign_key_only_left", "t", "solo"),
        ("foreign_key_only_right", "t", "otra"),
        ("foreign_key_changed", "t", "f1"),
        ("foreign_key_changed", "t", "f2"),
    ]
    by = {(c.kind, c.name): c for c in d.changes}
    c1 = by[(K.FOREIGN_KEY_CHANGED, "f1")]
    assert c1.left == "(a) -> p(id) ON DELETE CASCADE ON UPDATE NO ACTION"
    assert c1.right == "(a) -> p(id) ON DELETE SET NULL ON UPDATE NO ACTION"
    c2 = by[(K.FOREIGN_KEY_CHANGED, "f2")]
    assert (c2.left, c2.right) == ("f2", "f2_nueva") and is_rename(c2)
    assert not is_rename(c1)


@pytest.mark.parametrize(
    ("kw_a", "kw_b"),
    [
        ({"columns": ["b"]}, {}),
        ({"ref_table": "otra"}, {}),
        ({"ref_columns": ["otro"]}, {}),
        ({"on_update": "CASCADE"}, {}),
    ],
)
def test_fk_cada_atributo_cambia(kw_a, kw_b):
    base = {"columns": ["a"], "ref_table": "p", "ref_columns": ["id"]}
    cols = [col("a"), col("b")]
    a = snap(table("t", cols, fks=[fk("f", **{**base, **kw_a})]))
    b = snap(table("t", cols, fks=[fk("f", **{**base, **kw_b})]))
    assert kinds(diff_snapshots(a, b)) == [("foreign_key_changed", "t", "f")]


def test_motores_distintos_error():
    with pytest.raises(SchemaDiffError, match="motores distintos"):
        diff_snapshots(snap(engine=Engine.MYSQL), snap(engine=Engine.POSTGRESQL))
    with pytest.raises(SchemaDiffError):
        diff_snapshots(snap(engine=Engine.MYSQL), snap(engine=Engine.MARIADB))
    assert issubclass(SchemaDiffError, ValueError)


def test_duplicados_error():
    dup = snap(table("t", [col("a")]), table("t", [col("b")]))
    with pytest.raises(SchemaDiffError, match="repetido"):
        diff_snapshots(dup, snap())
    with pytest.raises(SchemaDiffError, match="columna"):
        diff_snapshots(snap(table("t", [col("a"), col("a")])), snap(table("t")))
    with pytest.raises(SchemaDiffError, match="índice"):
        dup_idx = table("t", [col("a")], indexes=[idx("i", "a"), idx("i", "a")])
        diff_snapshots(snap(dup_idx), snap(table("t")))


def test_ignore_tables():
    a = snap(table("a", [col("x")]), table("log", [col("x")]))
    b = snap(table("b", [col("x")]), table("log", [col("y")]))
    d = diff_snapshots(a, b, ignore_tables={"log", "b"})
    assert kinds(d) == [("table_only_left", "a", None)]
    assert diff_snapshots(a, b, ignore_tables=["a", "b", "log"]).changes == ()


def test_ignore_extra():
    a = snap(table("t", [col("x", extra="auto_increment"), col("y", extra="")]))
    b = snap(table("t", [col("x"), col("y", "text")]))
    assert len(diff_snapshots(a, b).changes) == 2
    d = diff_snapshots(a, b, ignore_extra=True)
    assert [(c.name, c.left, c.right) for c in d.changes] == [("y", "int", "text")]
    solo = diff_snapshots(
        snap(table("t", [col("z", extra="auto_increment")])), snap(table("t")), ignore_extra=True
    )
    assert solo.changes[0].left == "int NULL"


def test_orden_aleatorio_de_entrada_no_cambia_el_resultado():
    cols = [col(f"c{i}", "int" if i % 2 else "text") for i in range(6)]
    t = table(
        "t",
        cols,
        pk=["c0"],
        indexes=[idx(f"i{i}", [f"c{i}"]) for i in range(4)],
        fks=[fk(f"f{i}", [f"c{i}"], "p", ["id"]) for i in range(4)],
    )
    u = table(
        "t",
        [col(c.name, "bigint") for c in cols[:4]] + cols[4:],
        pk=["c0"],
        indexes=[idx(f"i{i}", [f"c{i + 1}"]) for i in range(4)],
        fks=[fk(f"f{i}", [f"c{i}"], "q", ["id"]) for i in range(3)],
    )
    expected = diff_snapshots(snap(t, table("z")), snap(u))
    rng = random.Random(7)  # noqa: S311
    for _ in range(25):

        def shuf(x):
            items = list(x)
            rng.shuffle(items)
            return items

        def mix(tb):
            return table(
                tb.name, shuf(tb.columns), tb.primary_key, shuf(tb.indexes), shuf(tb.foreign_keys)
            )

        got = diff_snapshots(snap(*shuf([mix(t), table("z")])), snap(mix(u)))
        assert got == expected


def test_orden_de_salida_tabla_kind_nombre():
    a = snap(table("b", [col("x"), col("a")]), table("a", [col("q")]))
    b = snap(table("b", [col("y"), col("a", "text")]), table("c"))
    d = diff_snapshots(a, b)
    assert kinds(d) == [
        ("table_only_left", "a", None),
        ("column_only_left", "b", "x"),
        ("column_only_right", "b", "y"),
        ("column_changed", "b", "a"),
        ("table_only_right", "c", None),
    ]


def test_simetria():
    cols = [col("a"), col("b", "text")]
    a = snap(
        table("t", cols, pk=["a"], indexes=[idx("i", ["a"]), idx("j", ["b"])]),
        table("s"),
    )
    b = snap(
        table("t", [col("a", "bigint"), col("c")], pk=["a", "c"], indexes=[idx("k", ["a"])]),
        table("u"),
    )
    ab, ba = diff_snapshots(a, b), diff_snapshots(b, a)
    mirror = {
        K.TABLE_ONLY_LEFT: K.TABLE_ONLY_RIGHT,
        K.TABLE_ONLY_RIGHT: K.TABLE_ONLY_LEFT,
        K.COLUMN_ONLY_LEFT: K.COLUMN_ONLY_RIGHT,
        K.COLUMN_ONLY_RIGHT: K.COLUMN_ONLY_LEFT,
        K.INDEX_ONLY_LEFT: K.INDEX_ONLY_RIGHT,
        K.INDEX_ONLY_RIGHT: K.INDEX_ONLY_LEFT,
    }

    def flip(c):
        return (mirror.get(c.kind, c.kind), c.table, c.name, c.right, c.left)

    def canon(t):
        kind, table_, name, left, right = t
        return (
            kind,
            table_,
            left if left and not left.startswith("(") and kind == K.INDEX_CHANGED else name,
            left,
            right,
        )

    assert sorted(map(canon, map(flip, ab.changes)), key=repr) == sorted(
        map(canon, ((c.kind, c.table, c.name, c.left, c.right) for c in ba.changes)), key=repr
    )
    assert any(c.kind == K.INDEX_CHANGED for c in ab.changes)
