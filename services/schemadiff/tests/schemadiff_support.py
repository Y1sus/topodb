# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Constructores cortos de instantáneas para las pruebas de schemadiff.
from tdb_contracts import (
    ColumnSchema,
    Engine,
    ForeignKeySchema,
    IndexSchema,
    SchemaSnapshot,
    TableSchema,
)


def col(name, type_name="int", nullable=True, default=None, extra=""):
    return ColumnSchema(name, type_name, nullable, default, extra)


def table(name, columns=(), pk=(), indexes=(), fks=()):
    return TableSchema(name, tuple(columns), tuple(pk), tuple(indexes), tuple(fks))


def snap(*tables, engine=Engine.MYSQL, database="db"):
    return SchemaSnapshot(engine, database, tuple(tables))


def idx(name, columns, unique=False):
    return IndexSchema(name, tuple(columns), unique)


def fk(name, columns, ref_table, ref_columns, on_delete=None, on_update=None):
    return ForeignKeySchema(
        name, tuple(columns), ref_table, tuple(ref_columns), on_delete, on_update
    )


def kinds(diff):
    return [(c.kind.value, c.table, c.name) for c in diff.changes]
