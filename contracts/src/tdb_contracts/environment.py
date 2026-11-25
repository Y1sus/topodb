# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato Environment: ambiente (color y nombre de su política de protección).
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from tdb_contracts._validate import SLUG_RE, check_keys, expect_mapping, get_str
from tdb_contracts.version import SCHEMA_VERSION

COLOR_RE = re.compile(r"^(#[0-9a-fA-F]{6}|[a-z]{3,20})$")


@dataclass(frozen=True, slots=True)
class Environment:
    name: str
    color: str
    policy: str

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> Environment:
        d = expect_mapping(data, path)
        check_keys(d, path, ["name", "color", "policy"], versioned=True)
        return cls(
            name=get_str(d, "name", path, pattern=SLUG_RE),
            color=get_str(d, "color", path, pattern=COLOR_RE),
            policy=get_str(d, "policy", path, pattern=SLUG_RE),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "name": self.name,
            "color": self.color,
            "policy": self.policy,
        }
