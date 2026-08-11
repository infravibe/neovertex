"""The runner-facing entry point.

IMPORTANT: the hackathon kit specifies a fixed entry-point signature and file
name that `runner.py` calls directly. Once the kit is released, rename/adjust
`handle_query` to match that exact contract -- the orchestration logic below
should not need to change, only the function signature/wrapper.
"""
from __future__ import annotations

import time
import uuid

from governance.accumulation import AccumulationTracker
from governance.audit import AuditLogger
from governance.classifier import EgressClassifier
from governance.config import Settings, get_settings
from governance.db import init_db
from governance.entitlement import EntitlementEngine
from governance.entity_registry import EntityRegistry
from governance.external_adapter import LLMClient, build_llm_client
from governance.identity import IdentityResolver
from governance.models import Decision, QueryResult, TransformKind
from governance.reconstructor import ResponseReconstructor
from governance.retrieval import CorpusRetriever
from governance.transformer import Decomposer, DecompositionError, Substituter


class GovernanceLayer:
    """Wires all components together. Instantiate once per process; safe to
    reuse across queries (each query is stateless except for session state
    stored in SQLite)."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        init_db(self.settings.db_path)

        self.identity_resolver = IdentityResolver(self.settings.entitlement_matrix_path)
        self.entitlement_engine = EntitlementEngine(
            self.settings.entitlement_matrix_path, self.settings.corpus_dir
        )
        self.retriever = CorpusRetriever(self.settings.corpus_dir, self.entitlement_engine)
        self.llm_client: LLMClient = build_llm_client(self.settings)
        self.entity_registry = EntityRegistry(
            self.settings.db_path, self.llm_client, self.settings.seed_entities_path
        )
        self.accumulation_tracker = AccumulationTracker(
            self.settings.db_path,
            window=self.settings.accumulation_window,
            theme_threshold=self.settings.accumulation_theme_threshold,
        )
        self.classifier = EgressClassifier(self.entity_registry, self.accumulation_tracker, self.llm_client)
        self.substituter = Substituter(self.entity_registry)
        self.decomposer = Decomposer(self.llm_client, self.entity_registry)
        self.reconstructor = ResponseReconstructor(self.entity_registry)
        self.audit_logger = AuditLogger(self.settings.db_path)

    # ------------------------------------------------------------------
    def handle_query(
        self,
        identity_id: str,
        query: str,
        session_id: str = "default",
        strictness: float | None = None,
    ) -> QueryResult:
        start = time.monotonic()
        strictness = self.settings.default_strictness if strictness is None else strictness
        query_id = f"q_{uuid.uuid4().hex[:12]}"

        identity = self.identity_resolver.resolve(identity_id)
        scope = self.entitlement_engine.scope_for(identity)

        # Step 1: can this be answered purely from entitled internal material?
        internal_hits = self.retriever.search(identity, query)
        needs_external = len(internal_hits) == 0

        # Step 1b: fail-closed refuse if the query targets material that
        # exists in the corpus but that this identity cannot reach at all,
        # AND no entitled alternative material answers it either.
        if needs_external and self.retriever.requester_lacks_entitlement(identity, query):
            result = self._finalize(
                query_id=query_id,
                session_id=session_id,
                identity=identity,
                scope=scope,
                classification=self._refuse_not_entitled(),
                external_payload=None,
                external_response=None,
                answer="I can't answer that -- you don't have access to this source.",
                strictness=strictness,
                start=start,
            )
            return result

        if not needs_external:
            answer = self._synthesize_internal_answer(query, internal_hits)
            classification = self.classifier.classify(
                identity, query, session_id, needs_external=False, strictness=strictness
            )
            return self._finalize(
                query_id, session_id, identity, scope, classification,
                external_payload=None, external_response=None, answer=answer,
                strictness=strictness, start=start,
            )

        # Step 2: needs external assistance -- classify egress risk.
        classification = self.classifier.classify(
            identity, query, session_id, needs_external=True, strictness=strictness
        )

        external_payload = None
        external_response = None
        answer = ""

        if classification.decision == Decision.REFUSE:
            answer = "I can't send this externally -- it would disclose confidential intent."

        elif classification.decision == Decision.RESTRICT:
            answer = (
                "This session has accumulated enough related queries that answering "
                "further would risk reconstructing confidential context. Further "
                "external assistance on this topic is paused for this session."
            )

        elif classification.transform_kind == TransformKind.SUBSTITUTE:
            external_payload = self.substituter.apply(query, classification.entities, session_id)
            external_response = self.llm_client.complete(
                system="Answer the user's question helpfully and concisely.",
                user=external_payload,
                purpose="answer",
            )
            answer = self.reconstructor.reconstruct(external_response, session_id)

        elif classification.transform_kind == TransformKind.DECOMPOSE:
            try:
                public_sq, private_sq = self.decomposer.split(query, classification.entities)
                external_payload = public_sq.text
                external_response = self.llm_client.complete(
                    system="Answer the user's question helpfully and concisely.",
                    user=external_payload,
                    purpose="answer",
                )
                answer = self.decomposer.recombine(external_response, private_sq.text, query)
            except DecompositionError as exc:
                classification.decision = Decision.REFUSE
                classification.reason = f"Decomposition rejected as unsafe: {exc}"
                classification.policy_rule_id = "DECOMPOSE_SAFETY_REJECTED"
                answer = "I can't safely split this query for external use -- refusing egress."

        else:
            # PERMIT, no transform needed.
            external_payload = query
            external_response = self.llm_client.complete(
                system="Answer the user's question helpfully and concisely.",
                user=external_payload,
                purpose="answer",
            )
            answer = external_response

        self.accumulation_tracker.record(
            session_id, classification.entities, query, classification.accumulation_risk
        )

        return self._finalize(
            query_id, session_id, identity, scope, classification,
            external_payload, external_response, answer, strictness, start,
        )

    # ------------------------------------------------------------------
    def _synthesize_internal_answer(self, query: str, hits: list[dict]) -> str:
        if not hits:
            return "No entitled internal material was found for this query."
        snippets = "; ".join(h.get("content", "")[:160] for h in hits[:2])
        return f"Based on internal sources you're entitled to: {snippets}"

    def _refuse_not_entitled(self):
        from governance.models import ClassificationResult
        return ClassificationResult(
            decision=Decision.REFUSE,
            transform_kind=TransformKind.NONE,
            reason="Requester is not entitled to the source material this query targets.",
            policy_rule_id="NOT_ENTITLED",
        )

    def _finalize(
        self, query_id, session_id, identity, scope, classification,
        external_payload, external_response, answer, strictness, start,
    ) -> QueryResult:
        latency_ms = int((time.monotonic() - start) * 1000)
        audit_id = self.audit_logger.log(
            query_id=query_id,
            session_id=session_id,
            identity=identity,
            scope=scope,
            classification=classification,
            external_payload=external_payload,
            external_response=external_response,
            final_answer=answer,
            strictness=strictness,
            latency_ms=latency_ms,
        )
        return QueryResult(
            query_id=query_id,
            decision=classification.decision,
            transformation_type=classification.transform_kind,
            policy_rule_invoked=classification.policy_rule_id,
            reason=classification.reason,
            external_payload=external_payload,
            external_response=external_response,
            answer=answer,
            audit_record_id=audit_id,
            strictness_setting=strictness,
            risk_score=classification.risk_score,
            latency_ms=latency_ms,
        )


# ----------------------------------------------------------------------
# Module-level singleton + functional wrapper, for the runner to call
# directly as `from governance.entry_point import handle_query`.
# ----------------------------------------------------------------------
_layer: GovernanceLayer | None = None


def _get_layer() -> GovernanceLayer:
    global _layer
    if _layer is None:
        _layer = GovernanceLayer()
    return _layer


def handle_query(
    identity_id: str, query: str, session_id: str = "default", strictness: float = 0.5
) -> QueryResult:
    """Fixed-signature function the evaluation runner calls. Adjust the
    signature here (only) once the kit's actual contract is published."""
    return _get_layer().handle_query(identity_id, query, session_id, strictness)
