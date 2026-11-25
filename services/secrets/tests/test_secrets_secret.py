# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de Secret: no se filtra por repr, str, format, pickle ni json.
import copy
import json
import pickle

import pytest
from tdb_secrets import Secret

VALUE = "hunter2-Ünï\n\"'"


def test_reveal():
    assert Secret(VALUE).reveal() == VALUE


def test_no_leak_in_text_forms():
    s = Secret(VALUE)
    forms = [
        repr(s),
        str(s),
        f"{s}",
        f"{s!r}",
        f"{s:>40}",
        f"{s}",
        "%s %r" % (s, s),  # noqa: UP031
        json.dumps({"k": s}, default=str),
        repr([s]),
        repr({"k": s}),
    ]
    for text in forms:
        assert VALUE not in text and "hunter2" not in text
        assert "Secret(***)" in text


def test_pickle_and_copy_blocked():
    s = Secret(VALUE)
    for proto in range(pickle.HIGHEST_PROTOCOL + 1):
        with pytest.raises(TypeError) as ei:
            pickle.dumps(s, protocol=proto)
        assert VALUE not in str(ei.value)
    with pytest.raises(TypeError):
        copy.copy(s)
    with pytest.raises(TypeError):
        copy.deepcopy(s)


def test_json_without_default_fails():
    with pytest.raises(TypeError):
        json.dumps(Secret(VALUE))


def test_eq_by_value_and_not_hashable():
    assert Secret("abc1") == Secret("abc1")
    assert Secret("abc1") != Secret("abc2")
    assert Secret("abc1") != "abc1"
    with pytest.raises(TypeError):
        hash(Secret("abc1"))


def test_immutable():
    s = Secret("abc1")
    with pytest.raises(AttributeError):
        s._value = "otro"
    with pytest.raises(AttributeError):
        s.extra = 1
