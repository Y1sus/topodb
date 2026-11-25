# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de slugs de ids, unicidad y análisis de jdbc-url.
import pytest
from importer_support import synth
from tdb_contracts import Engine
from tdb_contracts._validate import SLUG_RE
from tdb_importer.jdbc import JdbcError, engine_for, parse_url
from tdb_importer.slug import slugify, unique_slug


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("Local MySQL", "local-mysql"),
        ("  --Hola__Mundo!!  ", "hola-mundo"),
        ("Café Ñandú", "cafe-nandu"),
        ("A///B", "a-b"),
        ("UPPER", "upper"),
    ],
)
def test_slugify(text, slug):
    assert slugify(text) == slug


@pytest.mark.parametrize("text", ["", "   ", "!!!", "日本語", "🚀"])
def test_slugify_vacio_usa_fallback(text):
    assert slugify(text) == "conexion"
    assert slugify(text, "default") == "default"


def test_slugify_recorta_a_64_sin_guion_final():
    s = slugify("a" * 63 + " " + "b" * 20)
    assert len(s) <= 64
    assert not s.endswith("-")
    assert SLUG_RE.fullmatch(s)


def test_unique_slug_sufijos():
    used: set[str] = set()
    assert [unique_slug("x", used) for _ in range(3)] == ["x", "x-2", "x-3"]


def test_unique_slug_respeta_64_con_sufijo():
    used: set[str] = set()
    base = "a" * 64
    ids = [unique_slug(base, used) for _ in range(12)]
    assert len(set(ids)) == 12
    assert all(len(i) <= 64 and SLUG_RE.fullmatch(i) for i in ids)
    assert ids[1].endswith("-2")
    assert ids[10].endswith("-11")


def test_ids_de_nombres_hostiles_validos_y_unicos():
    for name in synth.HOSTILE_NAMES:
        used: set[str] = set()
        ids = [unique_slug(slugify(name), used) for _ in range(5)]
        assert len(set(ids)) == 5
        assert all(SLUG_RE.fullmatch(i) for i in ids)


@pytest.mark.parametrize(
    ("ref", "engine"),
    [
        ("mysql.8", Engine.MYSQL),
        ("mysql", Engine.MYSQL),
        ("MariaDB", Engine.MARIADB),
        ("postgresql", Engine.POSTGRESQL),
        ("postgresql.12", Engine.POSTGRESQL),
        ("oracle", None),
        ("", None),
    ],
)
def test_engine_for(ref, engine):
    assert engine_for(ref) is engine


def test_parse_url_variantes():
    t = parse_url("jdbc:postgresql://h:5432/postgres?ssl=true", Engine.POSTGRESQL)
    assert (t.host, t.port, t.database) == ("h", 5432, "postgres")
    t = parse_url("jdbc:postgresql://h/db", Engine.POSTGRESQL)
    assert (t.port, t.database) == (None, "db")
    t = parse_url("jdbc:mysql://h:3306", Engine.MYSQL)
    assert (t.port, t.database) == (3306, None)
    t = parse_url("jdbc:mysql://h:3306/", Engine.MYSQL)
    assert t.database is None
    t = parse_url("jdbc:mariadb://u:clave@h:3307/x", Engine.MARIADB)
    assert t.host == "h"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "garbage",
        "jdbc:mysql://",
        "jdbc:mysql://h:xx",
        "jdbc:mysql://h:",
        "jdbc:mysql://a:1,b:2/db",
        "jdbc:postgresql://h:5432/x",
    ],
)
def test_parse_url_invalidas(url):
    with pytest.raises(JdbcError):
        parse_url(url, Engine.MYSQL)
