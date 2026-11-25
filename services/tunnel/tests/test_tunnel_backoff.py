# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del generador de backoff exponencial con jitter.
# ruff: noqa: S311
import random
from itertools import islice

import pytest
from tdb_tunnel import backoff


def take(n, **kw):
    return list(islice(backoff(**kw), n))


def test_sin_jitter_crece_y_respeta_cap():
    assert take(6, base=1, factor=2, cap=10, jitter=0) == [1, 2, 4, 8, 10, 10]


def test_jitter_acotado_con_semilla_fija():
    vals = take(50, base=1, factor=2, cap=30, jitter=0.25, rng=random.Random(7))
    raw = [min(30, 2**i) for i in range(50)]
    for v, r in zip(vals, raw, strict=True):
        assert r * 0.75 - 1e-9 <= v <= min(30, r * 1.25) + 1e-9
    assert all(v <= 30 for v in vals)


def test_determinista_con_misma_semilla():
    a = take(10, rng=random.Random(1))
    b = take(10, rng=random.Random(1))
    assert a == b
    assert a != take(10, rng=random.Random(2))


def test_jitter_distinto_de_cero_varia():
    vals = take(20, base=5, factor=1, cap=5, jitter=0.5, rng=random.Random(3))
    assert len(set(vals)) > 1


@pytest.mark.parametrize(
    "kw",
    [{"base": 0}, {"factor": 0.5}, {"cap": 0}, {"jitter": 1}, {"jitter": -0.1}],
)
def test_parametros_invalidos(kw):
    with pytest.raises(ValueError):
        next(backoff(**kw))
