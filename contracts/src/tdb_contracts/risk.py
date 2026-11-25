# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Riesgos de una sentencia y acciones de política, con orden total de severidad.
from __future__ import annotations

from enum import StrEnum


class Risk(StrEnum):
    DELETE_WITHOUT_WHERE = "delete_without_where"
    UPDATE_WITHOUT_WHERE = "update_without_where"
    SELECT_WITHOUT_WHERE_OR_LIMIT = "select_without_where_or_limit"
    DROP = "drop"
    TRUNCATE = "truncate"
    DDL = "ddl"
    WRITE = "write"
    UNCLASSIFIED = "unclassified"


class Action(StrEnum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    CONFIRM_TYPING_NAME = "confirm_typing_name"
    BLOCK = "block"

    @property
    def rank(self) -> int:
        return _RANK[self]

    def __lt__(self, other: object) -> bool:
        return self.rank < other.rank if isinstance(other, Action) else NotImplemented

    def __le__(self, other: object) -> bool:
        return self.rank <= other.rank if isinstance(other, Action) else NotImplemented

    def __gt__(self, other: object) -> bool:
        return self.rank > other.rank if isinstance(other, Action) else NotImplemented

    def __ge__(self, other: object) -> bool:
        return self.rank >= other.rank if isinstance(other, Action) else NotImplemented


_RANK = {
    Action.ALLOW: 0,
    Action.CONFIRM: 1,
    Action.CONFIRM_TYPING_NAME: 2,
    Action.BLOCK: 3,
}


def stricter(*actions: Action) -> Action:
    """La acción más severa; sin argumentos devuelve ALLOW."""
    return max(actions, key=lambda a: a.rank, default=Action.ALLOW)
