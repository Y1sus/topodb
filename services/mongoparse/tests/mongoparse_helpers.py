# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ayudas de las pruebas de mongoparse: etiqueta compacta de una sentencia.
from tdb_contracts import Risk

ORDER = [r.value for r in Risk]


def label(stmt) -> str:
    """'kind: riesgos | colecciones' con los riesgos en el orden del enum."""
    risks = " ".join(r for r in ORDER if r in {x.value for x in stmt.risks})
    tables = " ".join(stmt.tables)
    return (
        f"{stmt.kind.value}:" + (f" {risks}" if risks else "") + (f" | {tables}" if tables else "")
    )


def risks(stmt) -> set[str]:
    return {r.value for r in stmt.risks}
