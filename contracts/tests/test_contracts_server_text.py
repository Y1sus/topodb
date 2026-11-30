# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de ServerText: se usa como texto, entrega la forma anidada y sobrevive al resultado.
import copy
import json
import pickle

import pytest
from tdb_contracts import (
    ArrayText,
    Column,
    ContractError,
    EditKind,
    JsonText,
    QueryResult,
    RowChange,
    ServerText,
)


def test_es_el_texto_del_servidor_y_anida_bajo_demanda():
    seen = []

    def parse(text):
        seen.append(text)
        return json.loads(text)

    value = JsonText('{"a": 1}', parse)
    assert value == '{"a": 1}' and isinstance(value, str) and seen == []
    assert type(str(value)) is str and type(value[:2]) is str
    assert value.nested() == {"a": 1} and seen == ['{"a": 1}']


@pytest.mark.parametrize("parse", [None, json.loads])
def test_sin_lector_o_con_lector_que_falla_devuelve_el_texto(parse):
    out = ArrayText("{x}", parse).nested()
    assert out == "{x}" and type(out) is str


def test_sobrevive_al_resultado_y_a_las_copias():
    value = ArrayText("{1}", lambda text: [1])
    result = QueryResult((Column("a", "int4[]"),), rows=((value,),))
    assert result.rows[0][0] is value and copy.deepcopy(result.rows)[0][0] is value
    back = pickle.loads(pickle.dumps(value))  # noqa: S301
    assert type(back) is ArrayText and back == "{1}" and isinstance(back, ServerText)


def test_una_edicion_exige_texto_plano():
    value = JsonText("[1]")
    with pytest.raises(ContractError):
        RowChange(EditKind.INSERT, {}, {"a": value})
    assert RowChange(EditKind.INSERT, {}, {"a": str(value)}).values["a"] == "[1]"
