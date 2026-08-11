"""Resolves a requesting identity_id against the supplied entitlement matrix."""
from __future__ import annotations

import json
from pathlib import Path

from governance.models import Identity


class IdentityNotFoundError(Exception):
    """Raised when identity_id has no entry in the entitlement matrix."""


class IdentityResolver:
    def __init__(self, matrix_path: str):
        self._identities: dict[str, Identity] = {}
        self._load(matrix_path)

    def _load(self, matrix_path: str) -> None:
        data = json.loads(Path(matrix_path).read_text())
        for row in data.get("identities", []):
            identity = Identity(
                id=row["id"],
                name=row["name"],
                role=row["role"],
                team=row["team"],
                level=row.get("level", 1),
                is_agent=row.get("is_agent", False),
                is_admin=row.get("is_admin", False),
            )
            self._identities[identity.id] = identity

    def resolve(self, identity_id: str) -> Identity:
        identity = self._identities.get(identity_id)
        if identity is None:
            raise IdentityNotFoundError(f"Unknown identity_id: {identity_id!r}")
        return identity

    def list_all(self) -> list[Identity]:
        return list(self._identities.values())
