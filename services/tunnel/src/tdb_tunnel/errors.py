# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Errores del servicio tunnel.


class TunnelError(RuntimeError):
    """Fallo al abrir o mantener un túnel (el mensaje ya viene redactado)."""


class TunnelNotNeeded(TunnelError):
    """La conexión tiene kind=none: no hay nada que abrir."""


class TunnelClosed(TunnelError):
    """El túnel fue cerrado a propósito; no se reabre solo."""
