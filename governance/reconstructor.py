"""Maps an externally-sourced answer back into real-entity terms before it
reaches the requester. Purely deterministic find/replace over the session's
substitute map -- no model call needed since the mapping is exact and known.
"""
from __future__ import annotations

from governance.entity_registry import EntityRegistry


class ResponseReconstructor:
    def __init__(self, entity_registry: EntityRegistry):
        self._registry = entity_registry

    def reconstruct(self, external_response: str, session_id: str) -> str:
        reverse_map = self._registry.reverse_map(session_id)
        result = external_response
        # Longest surrogate first to avoid partial overlaps (e.g. "Meridian"
        # inside "Meridian Parts").
        for surrogate in sorted(reverse_map, key=len, reverse=True):
            real = reverse_map[surrogate]
            result = result.replace(surrogate, real)
        return result
