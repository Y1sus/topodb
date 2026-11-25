# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Error de validación de contratos con la ruta exacta del campo.


class ContractError(ValueError):
    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path or '<raíz>'}: {message}")
