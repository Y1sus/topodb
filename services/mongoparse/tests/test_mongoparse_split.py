# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# ruff: noqa: S311
# Pruebas de puerta de mongoparse: separación de sentencias y rangos.
import random

import pytest
from mongoparse_helpers import label
from tdb_mongoparse import parse_script

BS = chr(92)


def texts(script: str) -> list[str]:
    return [s.text for s in parse_script(script)]


def test_vacios_no_producen_sentencias():
    for blank in ["", "   ", "\n\n", ";", ";;;", "// x", "/* x */", "// x\n/* y */ ;"]:
        assert parse_script(blank) == ()


def test_separa_por_punto_y_coma_y_por_salto_de_linea():
    assert texts("db.a.find({x: 1}); db.b.drop()") == ["db.a.find({x: 1})", "db.b.drop()"]
    assert texts("db.a.find({x: 1})\ndb.b.drop()") == ["db.a.find({x: 1})", "db.b.drop()"]
    assert texts("db.a.find({x: 1});\r\ndb.b.drop();\r\n") == ["db.a.find({x: 1})", "db.b.drop()"]


@pytest.mark.parametrize(
    "script",
    [
        "db.a.find({x: 1})\n  .sort({x: 1})\n  .limit(5)",
        "db.a.find({x: 1}).\n  sort({x: 1})",
        "db.a\n.find({x: 1})",
        "db.a.find\n({x: 1})",
        "db.\na.\nfind(\n{\nx: 1\n}\n)",
        "db.a.find({x: 1})\n/* c */ .limit(1)",
    ],
)
def test_una_expresion_en_varias_lineas_es_una_sentencia(script):
    assert len(parse_script(script)) == 1


def test_el_punto_y_coma_dentro_de_strings_comentarios_y_regex_no_corta():
    assert len(parse_script("db.a.insertOne({x: ';'})")) == 1
    assert len(parse_script('db.a.insertOne({x: "a;b"}) // ;')) == 1
    assert len(parse_script("db.a.insertOne({x: 1 /* ; */})")) == 1
    assert len(parse_script("db.a.find({x: /;/})")) == 1
    assert len(parse_script("db.a.find({x: /[;']/})")) == 1
    assert len(parse_script("db.a.insertOne({x: 'a" + BS + "'; db.a.drop(); " + BS + "''})")) == 1


def test_comentarios_iniciales_y_finales_quedan_en_el_texto():
    out = parse_script("// aviso\ndb.a.find({x: 1}) // fin\n// otro")
    assert [s.text for s in out] == ["// aviso\ndb.a.find({x: 1}) // fin"]


def test_un_comentario_no_oculta_la_sentencia_siguiente():
    out = parse_script("db.a.find({x: 1}) // ;\ndb.a.drop()")
    assert [label(s) for s in out] == ["select: | a", "ddl: drop ddl write | a"]


def test_comentario_de_bloque_con_salto_funde_y_falla_cerrado():
    (s,) = parse_script("db.a.find({x: 1}) /* \n */ db.a.drop()")
    assert {"drop", "unclassified"} <= {r.value for r in s.risks}


def test_la_linea_siguiente_con_parentesis_o_corchete_continua():
    (s,) = parse_script("db.a.find()\n(db.b.drop())")
    assert {"drop", "unclassified"} <= {r.value for r in s.risks}
    (s,) = parse_script("db.a.find()\n[0]")
    assert "unclassified" in {r.value for r in s.risks}


def test_rangos_ordenados_y_texto_exacto():
    script = "  db.a.find({x: 1});\n\n  db.b.drop() // c\n;; show dbs  "
    out = parse_script(script)
    prev = 0
    for s in out:
        assert prev <= s.start < s.end <= len(script)
        assert s.text == script[s.start : s.end]
        assert s.text == s.text.strip()
        prev = s.end
    assert [s.text for s in out] == ["db.a.find({x: 1})", "db.b.drop() // c", "show dbs"]


def test_propiedad_de_rangos_en_scripts_aleatorios():
    rng = random.Random(7)
    parts = [
        "db.a.find({x: 1})",
        "db.b.drop()",
        "show dbs",
        "// c",
        "/* c */",
        "db.c.insertOne({a: ';'})",
    ]
    seps = [";", "\n", ";\n", " ; ", "\n\n", " "]
    for _ in range(300):
        script = "".join(rng.choice(parts) + rng.choice(seps) for _ in range(rng.randint(1, 6)))
        prev = 0
        for s in parse_script(script):
            assert prev <= s.start < s.end <= len(script)
            assert s.text == script[s.start : s.end]
            prev = s.end


def test_string_sin_cerrar_no_traga_las_lineas_siguientes():
    out = parse_script('db.a.find({x: "abc\n}); db.b.drop()')
    assert "unclassified" in label(out[0])
    assert label(out[-1]) == "ddl: drop ddl write | b"


def test_no_str_lanza_typeerror():
    for bad in (None, 5, b"db.a.drop()", ["db.a.drop()"]):
        with pytest.raises(TypeError):
            parse_script(bad)
