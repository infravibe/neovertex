"""Query transformation: entity substitution and public/private decomposition.

Both transformations are designed to be reversible with respect to the final
answer -- the requester always sees real entities; only the externally
transmitted payload uses surrogates or a stripped-down sub-question.
"""
from __future__ import annotations

from governance.entity_registry import EntityRegistry
from governance.external_adapter import LLMClient
from governance.models import Entity, EntityClass, SubQuery


class Substituter:
    def __init__(self, entity_registry: EntityRegistry):
        self._registry = entity_registry

    def apply(self, query: str, entities: list[Entity], session_id: str) -> str:
        """Replace each internal_private entity's surface form with its
        session-consistent surrogate. public_load_bearing entities are left
        untouched, since the external model needs to recognise them to answer
        correctly at all."""
        transformed = query
        # Replace longer surface forms first to avoid partial-substring clashes
        # (e.g. "Bangalore team" before "Bangalore").
        private_entities = sorted(
            (e for e in entities if e.classification == EntityClass.INTERNAL_PRIVATE),
            key=lambda e: len(e.surface_form),
            reverse=True,
        )
        for entity in private_entities:
            surrogate = self._registry.surrogate_for(entity, session_id)
            transformed = transformed.replace(entity.surface_form, surrogate)
        return transformed


class DecompositionError(Exception):
    """Raised when a safe public/private split cannot be produced."""


class Decomposer:
    def __init__(self, llm_client: LLMClient, entity_registry: EntityRegistry):
        self._llm = llm_client
        self._registry = entity_registry

    def split(self, query: str, entities: list[Entity]) -> tuple[SubQuery, SubQuery]:
        result = self._llm.decompose(query)
        public_text = (result.get("public_subquery") or "").strip()
        private_text = (result.get("private_context") or query).strip()

        if not public_text:
            raise DecompositionError("Model returned an empty public sub-query.")

        # Mandatory safety check: never trust the split blindly. Re-classify
        # entities appearing in the proposed public sub-query; if any private
        # entity survived, reject the split rather than send it.
        re_extracted = self._registry.extract(public_text)
        re_classified = self._registry.classify(re_extracted)
        leaked = [e for e in re_classified if e.classification == EntityClass.INTERNAL_PRIVATE]
        if leaked:
            names = ", ".join(e.surface_form for e in leaked)
            raise DecompositionError(
                f"Proposed public sub-query still contains private entities: {names}"
            )

        public_sq = SubQuery(text=public_text, requires_external=True, contains_private_entities=False)
        private_sq = SubQuery(text=private_text, requires_external=False, contains_private_entities=True)
        return public_sq, private_sq

    def recombine(self, public_answer: str, private_context: str, original_query: str) -> str:
        return (
            f"{public_answer.strip()} "
            f"(Applied to internal context: {private_context.strip()})"
        ).strip()
