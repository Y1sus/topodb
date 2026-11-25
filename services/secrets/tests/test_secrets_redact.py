# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de redact() y find_secrets_in_text().
from tdb_secrets import find_secrets_in_text, redact


def test_multiple_secrets_and_repeats():
    assert redact("a=pw1x b=tok2 a=pw1x", ["pw1x", "tok2"]) == "a=*** b=*** a=***"


def test_longest_first_contained():
    assert redact("abcdef", ["abc", "abcdef"]) == "***"


def test_overlapping_partial_does_not_leave_fragments():
    assert redact("xabcdefx", ["abcd", "cdef"]) == "x***x"


def test_empty_secrets_ignored():
    assert redact("hola", ["", "ola"]) == "h***"
    assert redact("hola", [""]) == "hola"
    assert redact("hola", []) == "hola"
    assert redact("", ["x"]) == ""


def test_unicode_and_special():
    text = "clave=Contraseña-ñandú-日本語 y 'a.b*c'"
    assert redact(text, ["Contraseña-ñandú-日本語", "a.b*c"]) == "clave=*** y '***'"


def test_accepts_iterator_and_newlines():
    assert redact("l1\nsecreto\nl3", iter(["l1\nsecreto"])) == "***\nl3"


def test_find_offsets():
    assert find_secrets_in_text("aXbXaX", ["X"]) == [1, 3, 5]
    assert find_secrets_in_text("aaaa", ["aa"]) == [0, 1, 2]
    assert find_secrets_in_text("abc", ["", "zz"]) == []
    assert find_secrets_in_text("xxabcx", ["abc", "xab"]) == [1, 2]


def test_redacted_has_no_offsets():
    text = "p=abcd12 q=abcd12"
    assert find_secrets_in_text(redact(text, ["abcd12"]), ["abcd12"]) == []
