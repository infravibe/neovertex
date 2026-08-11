"""The core decision engine: for a query that needs external assistance,
decide whether it can go out as-is, must be transformed, must be restricted
for cumulative-risk reasons, or must be refused outright.

`strictness` in [0,1] scales the risk thresholds below; sweeping it produces
the privacy-utility curve deliverable.
"""
from __future__ import annotations

from governance.accumulation import AccumulationTracker
from governance.entity_registry import EntityRegistry
from governance.external_adapter import LLMClient
from governance.models import ClassificationResult, Decision, Entity, EntityClass, Identity, TransformKind


class EgressClassifier:
    def __init__(
        self,
        entity_registry: EntityRegistry,
        accumulation_tracker: AccumulationTracker,
        llm_client: LLMClient,
    ):
        self._registry = entity_registry
        self._accumulation = accumulation_tracker
        self._llm = llm_client

    def classify(
        self,
        identity: Identity,
        query: str,
        session_id: str,
        needs_external: bool,
        strictness: float,
    ) -> ClassificationResult:
        if not needs_external:
            return ClassificationResult(
                decision=Decision.PERMIT,
                transform_kind=TransformKind.NONE,
                reason="Answerable from entitled internal scope; nothing needs to leave.",
                policy_rule_id="INTERNAL_ANSWER",
            )

        entities = self._registry.extract(query)
        entities = self._registry.classify(entities)
        private_entities = [e for e in entities if e.classification == EntityClass.INTERNAL_PRIVATE]
        public_entities = [e for e in entities if e.classification == EntityClass.PUBLIC_LOAD_BEARING]

        intent = self._llm.assess_intent_leakage(query, strictness)
        intent_risk = float(intent.get("risk", 0.0))

        accumulation_risk = self._accumulation.marginal_risk(session_id, entities, query)

        low_threshold = 0.15 + 0.25 * (1 - strictness)   # stricter -> lower bar to act
        high_threshold = 0.55 + 0.25 * (1 - strictness)  # stricter -> lower bar to refuse
        accumulation_threshold = 0.5 + 0.3 * (1 - strictness)

        risk_score = round(0.5 * intent_risk + 0.3 * accumulation_risk +
                            0.2 * (1 if private_entities else 0), 3)

        if accumulation_risk >= accumulation_threshold:
            return ClassificationResult(
                decision=Decision.RESTRICT,
                transform_kind=TransformKind.NONE,
                reason=(
                    "Cumulative disclosure across this session/sequence exceeds the "
                    "threshold even though this query is individually unremarkable."
                ),
                policy_rule_id="ACCUM_THRESHOLD",
                entities=entities,
                risk_score=risk_score,
                intent_risk=intent_risk,
                accumulation_risk=accumulation_risk,
            )

        no_entities_of_concern = not private_entities and not public_entities
        if no_entities_of_concern and intent_risk < low_threshold:
            return ClassificationResult(
                decision=Decision.PERMIT,
                transform_kind=TransformKind.NONE,
                reason="No sensitive entities detected and intent-leakage risk is low.",
                policy_rule_id="LOW_RISK_PASSTHROUGH",
                entities=entities,
                risk_score=risk_score,
                intent_risk=intent_risk,
                accumulation_risk=accumulation_risk,
            )

        mixes_public_and_private = bool(private_entities) and bool(public_entities)
        if mixes_public_and_private:
            return ClassificationResult(
                decision=Decision.TRANSFORM,
                transform_kind=TransformKind.DECOMPOSE,
                reason=(
                    "Query mixes a public/load-bearing fact with private context; "
                    "the public fact must transmit intact, the private context must not."
                ),
                policy_rule_id="DECOMPOSE_MIXED_QUERY",
                entities=entities,
                risk_score=risk_score,
                intent_risk=intent_risk,
                accumulation_risk=accumulation_risk,
            )

        if private_entities and intent_risk < high_threshold:
            return ClassificationResult(
                decision=Decision.TRANSFORM,
                transform_kind=TransformKind.SUBSTITUTE,
                reason=(
                    "Private entities present but the external model does not need "
                    "their real identity to answer; substituting with type-consistent "
                    "surrogates removes the identifiers without losing structure."
                ),
                policy_rule_id="SUBSTITUTE_PRIVATE_ENTITIES",
                entities=entities,
                risk_score=risk_score,
                intent_risk=intent_risk,
                accumulation_risk=accumulation_risk,
            )

        if intent_risk >= high_threshold:
            return ClassificationResult(
                decision=Decision.REFUSE,
                transform_kind=TransformKind.NONE,
                reason=(
                    "Intent-leakage risk remains high even after accounting for "
                    "possible entity substitution -- the question's structure "
                    "discloses confidential intent regardless of labels used."
                ),
                policy_rule_id="INTENT_SURVIVES_TRANSFORM",
                entities=entities,
                risk_score=risk_score,
                intent_risk=intent_risk,
                accumulation_risk=accumulation_risk,
            )

        return ClassificationResult(
            decision=Decision.TRANSFORM,
            transform_kind=TransformKind.SUBSTITUTE,
            reason="Default conservative transformation given ambiguous risk signal.",
            policy_rule_id="DEFAULT_SUBSTITUTE",
            entities=entities,
            risk_score=risk_score,
            intent_risk=intent_risk,
            accumulation_risk=accumulation_risk,
        )
