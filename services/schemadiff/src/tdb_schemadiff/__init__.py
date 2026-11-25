# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Servicio schemadiff: compara dos instantáneas de esquema (solo lectura, nunca genera DDL).
from tdb_schemadiff.diff import SchemaDiffError, diff_snapshots, is_rename, summarize
from tdb_schemadiff.render import render_text

__all__ = ["SchemaDiffError", "diff_snapshots", "is_rename", "render_text", "summarize"]
