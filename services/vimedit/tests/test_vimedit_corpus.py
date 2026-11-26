# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Corpus fijo generado con nvim: el motor debe dar el mismo texto, cursor y registros.
import tomllib
from pathlib import Path

import pytest
from tdb_vimedit.replay import replay

CASES = tomllib.loads((Path(__file__).parent / "corpus.toml").read_text(encoding="utf-8"))["case"]


def test_el_corpus_tiene_unos_sesenta_casos():
    assert len(CASES) == 60


@pytest.mark.parametrize("case", CASES, ids=[" ".join(c["tokens"])[:50] for c in CASES])
def test_motor_coincide_con_nvim(case):
    out = replay(case["text"], tuple(case["cursor"]), case["tokens"])
    assert out.text == case["want_text"]
    assert list(out.cursor) == case["want_cursor"]
    assert out.regs == case["want_regs"]
