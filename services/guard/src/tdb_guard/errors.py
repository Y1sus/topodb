# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Errores del guard: la política evaluada no es la del ambiente.


class PolicyMismatch(ValueError):
    def __init__(self, environment: str, expected: str, got: str) -> None:
        self.environment = environment
        self.expected = expected
        self.got = got
        super().__init__(f"el ambiente '{environment}' usa la política '{expected}', no '{got}'")
