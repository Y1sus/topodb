# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del `interval` de PostgreSQL: llega como el texto del servidor en toda conexión.
from types import SimpleNamespace

import psycopg
import pytest
from driver_fakes import PASSWORD, FakePgServer, make_conn
from psycopg.adapt import Transformer
from psycopg.pq import Format
from tdb_driver import open_driver, to_stable

INTERVAL, INTERVAL_ARRAY = 1186, 1187


def _load(raw, oid, data):
    """Decodifica como lo hace psycopg con los adaptadores de esa conexión."""
    tx = Transformer(SimpleNamespace(adapters=raw.adapters, connection=None))
    return tx.get_loader(oid, Format.TEXT).load(data)


@pytest.mark.parametrize(
    "text",
    [
        "1 year 2 mons",
        # IntervalStyle sql_standard: psycopg lanzaba NotImplementedError.
        "+1-2 -3 +4:05:06.000007",
        # Fuera del rango de timedelta: desbordaba en silencio y mostraba otro valor.
        "-178000000 years",
    ],
)
def test_interval_llega_como_el_texto_del_servidor_tambien_al_cambiar_de_base(text):
    srv = FakePgServer()
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    drv.use_database("otra")
    assert len(srv.connections) == 2
    for raw in srv.connections:
        assert to_stable(_load(raw, INTERVAL, text.encode())) == text
        array = f'{{"{text}",NULL}}'
        loaded = to_stable(_load(raw, INTERVAL_ARRAY, array.encode()))
        assert (loaded, loaded.nested()) == (array, [text, None])


def test_el_cargador_no_toca_los_adaptadores_globales_de_psycopg():
    before = psycopg.adapters.get_loader(INTERVAL, Format.TEXT)
    srv = FakePgServer()
    open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    assert srv.connections[0].adapters.get_loader(INTERVAL, Format.TEXT) is not before
    assert psycopg.adapters.get_loader(INTERVAL, Format.TEXT) is before
