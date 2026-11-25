# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Servicio tui de tdb: interfaz Textual que solo habla con la capa de sesión.
__all__ = ["TdbApp"]


def __getattr__(name: str):
    if name == "TdbApp":
        from tdb_tui.app import TdbApp  # noqa: PLC0415

        return TdbApp
    raise AttributeError(name)
