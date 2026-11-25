# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Servicio completion de tdb: motor de autocompletado SQL puro (sin UI ni E/S).
from tdb_completion import _paths

_paths.setup()

from tdb_completion._complete import complete  # noqa: E402
from tdb_completion._types import Catalog, Completion, CompletionKind  # noqa: E402
from tdb_completion.catalog import MemoryCatalog  # noqa: E402

__all__ = ["Catalog", "Completion", "CompletionKind", "MemoryCatalog", "complete"]
