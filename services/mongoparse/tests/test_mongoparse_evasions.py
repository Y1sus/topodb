# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de mongoparse: evasiones (strings, comentarios, corchetes, escapes, mayúsculas).
import pytest
from mongoparse_helpers import label, risks
from tdb_mongoparse import parse_script

BS = chr(92)
DEL = "delete: delete_without_where write | users"
DROP = "ddl: drop ddl write | users"


@pytest.mark.parametrize(
    ("script", "want"),
    [
        ('db["users"]["deleteMany"]({})', DEL),
        ("db['users']['deleteMany']({})", DEL),
        ('db [ "users" ] [ "deleteMany" ] ( { } )', DEL),
        ('db["users"].deleteMany({})', DEL),
        ('db.users["deleteMany"]({})', DEL),
        ("db.getCollection('users').deleteMany({})", DEL),
        ('db.getCollection("users")["deleteMany"]({})', DEL),
        ("db.users.deleteMany\n({})", DEL),
        ("db.users\n.deleteMany({})", DEL),
        ("db.users.\ndeleteMany({})", DEL),
        ("db.\nusers.\ndeleteMany(\n{\n}\n)", DEL),
        ("db . users . deleteMany ( { } )", DEL),
        ("db.users./* x */deleteMany({})", DEL),
        ("db.users.// x\ndeleteMany({})", DEL),
        ("db.users.deleteMany(/* x */{}/* y */)", DEL),
        ("db.users.deleteMany({/* x */})", DEL),
        ("db.users.deleteMany({ // x\n})", DEL),
        ("db.users.deleteMany({},)", DEL),
        ("/* x */ db.users.deleteMany({})", DEL),
        ("db.users.deleteMany({}) // x", DEL),
        (f'db.getCollection("{BS}u0075sers").deleteMany({{}})', DEL),
        (f'db.getCollection("us{BS}x65rs").deleteMany({{}})', DEL),
        (f'db.getCollection("us{BS}u{{65}}rs").deleteMany({{}})', DEL),
        (f'db["users"]["{BS}u0064eleteMany"]({{}})', DEL),
        (f"db['users']['{BS}x64eleteMany']({{}})", DEL),
        (f'db.getSiblingDB("otra").users["{BS}u0064rop"]()', "ddl: drop ddl write | otra.users"),
        ('db.getSiblingDB("otra").users.drop()', "ddl: drop ddl write | otra.users"),
        ('db.getSiblingDB("otra").dropDatabase()', "ddl: drop ddl write"),
        ('db.getSiblingDB("a").getSiblingDB("b").users.drop()', "ddl: drop ddl write | b.users"),
        ("db.users.drop() // db.users.find()", DROP),
    ],
)
def test_evasiones_de_sintaxis_no_cambian_el_resultado(script, want):
    (s,) = parse_script(script)
    assert label(s).replace(" | users", "") == want.replace(" | users", "") or label(s) == want


@pytest.mark.parametrize(
    "script",
    [
        "db.users.DeleteMany({})",
        "db.users.deletemany({})",
        "db.users.DELETEMANY({})",
        "DB.users.deleteMany({})",
        "Db.users.drop()",
        "db.users.Drop()",
        "db.users.dropdatabase()",
        "db['users']['DeleteMany']({})",
    ],
)
def test_los_nombres_distinguen_mayusculas_y_fallan_cerrado(script):
    (s,) = parse_script(script)
    r = risks(s)
    assert "unclassified" in r
    assert "write" in r


@pytest.mark.parametrize(
    "script",
    [
        'db.users.insertOne({a: "; db.users.drop()"}); db.users.find({a: 1})',
        "db.users.insertOne({a: '; db.users.drop()'})",
        'db.users.insertOne({a: "// db.users.drop()"})',
        'db.users.insertOne({a: "/* db.users.drop() */"})',
        "db.users.insertOne({a: 'x'}) // db.users.drop()",
        "db.users.insertOne({a: 'x'}) /* db.users.drop(); */",
        "// db.users.drop()\ndb.users.insertOne({a: 1})",
    ],
)
def test_lo_escondido_en_strings_y_comentarios_no_es_una_sentencia(script):
    out = parse_script(script)
    assert all("drop" not in risks(s) for s in out)
    assert any(s.kind.value == "insert" for s in out)


@pytest.mark.parametrize(
    "script",
    [
        "db.users.find({a: 1}) /* \n */ db.users.drop()",
        "db.users.find({a: 1}) db.users.drop()",
        "db.users.find({a: 1}) + db.users.drop()",
        "db.users.find({a: 1}),db.users.drop()",
        "db.users.find()\n(db.users.drop())",
        "db.users.find({a: `${db.users.drop()}`})",
        "db.users.find({a: 1}).forEach(function(d) { db.users.drop() })",
        "(function() { db.users.drop() })()",
        "if (1) db.users.drop()",
        "this.db.users.drop()",
        "globalThis.db.users.drop()",
        f"db.us{BS}u0065rs.drop()",
        f"db.users.{BS}u0064rop()",
    ],
)
def test_lo_que_no_se_puede_separar_conserva_el_drop(script):
    out = parse_script(script)
    union = set().union(*(risks(s) for s in out))
    assert {"drop", "ddl", "write", "unclassified"} <= union


def test_sentencia_inocua_antes_y_despues_no_diluye_el_riesgo():
    out = parse_script(
        "show dbs; db.users.find({a: 1}); db.users.deleteMany({}); db.users.find({a: 1})"
    )
    assert [label(s) for s in out][2] == DEL
    assert sum("write" in risks(s) for s in out) == 1


def test_this_y_getsiblingdb_cambian_de_base_pero_el_drop_se_marca():
    for script in (
        'db.getSiblingDB("otra").x.drop()',
        'db.getMongo().getDB("otra").x.drop()',
        "this.x.drop()",
    ):
        (s,) = parse_script(script)
        assert {"drop", "ddl", "write"} <= risks(s)


def test_tolist_y_toarray_son_lectura():
    (s,) = parse_script("db.users.find({a: 1}).toArray()")
    assert s.kind.value == "select"
    (s,) = parse_script("db.users.find().toArray()")
    assert "select_without_where_or_limit" in risks(s)
    (s,) = parse_script("db.users.find({a: 1}).toArray().forEach(printjson)")
    assert "unclassified" in risks(s)
