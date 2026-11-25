# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Utilidades de las pruebas de completion: catálogo fijo, marcador de cursor y catálogos rotos.
from __future__ import annotations

from tdb_completion import Completion, MemoryCatalog, complete
from tdb_contracts import Engine

TIENDA = MemoryCatalog(
    {
        "tienda": {
            "clientes": ["id", "razon_social", "rfc", "email", "fecha_alta", "estatus"],
            "pedidos": ["id", "cliente_id", "total", "fecha_pedido", "estatus"],
            "pedido_items": ["id", "pedido_id", "producto_id", "cantidad", "precio"],
            "productos": ["id", "nombre", "sku", "precio", "Precio Lista"],
            "usuarios": ["id", "user", "order", "Nombre", "mi columna"],
        },
        "rh": {"empleados": ["id", "nombre", "puesto"], "Mis Datos": ["clave", "valor"]},
        "reportes": {},
    },
    default="tienda",
)
ENGINES = {"my": Engine.MYSQL, "ma": Engine.MARIADB, "pg": Engine.POSTGRESQL}


def mark(text: str) -> tuple[str, int]:
    i = text.index("|")
    return text[:i] + text[i + 1 :], i


def run(text: str, engine: Engine, catalog=TIENDA, **kw) -> list[Completion]:
    t, c = mark(text)
    return complete(t, c, catalog, engine, **kw)


class Raising:
    def databases(self):
        raise RuntimeError("boom")

    def tables(self, database=None):
        raise RuntimeError("boom")

    def columns(self, table, database=None):
        raise RuntimeError("boom")


class Weird:
    def databases(self):
        return None

    def tables(self, database=None):
        return ["clientes", "clientes", None, 3, "", "pedidos"]

    def columns(self, table, database=None):
        return ["id", "id", None, 7, "email", "email"]
