# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Errores del servicio export.


class ExportError(Exception):
    pass


class ExportCancelled(ExportError):
    pass


class ExportExists(ExportError):
    pass
