# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Servicio sqlparse: separa scripts SQL en sentencias y las clasifica por riesgo (falla cerrado).
from tdb_sqlparse._script import parse_script

__all__ = ["parse_script"]
