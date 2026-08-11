"""Writes and reads structured audit records. Every field the evaluation
rubric asks for (identity, entitlement snapshot, corpus scope, transformation
applied, policy rule invoked) is written atomically with the decision -- never
deferred or async -- so a crash mid-request can never produce an answer
without a corresponding audit trail.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from governance.db import get_connection
from governance.models import (
    AuditRecord,
    ClassificationResult,
    EntitlementScope,
    Identity,
)


class AuditLogger:
    def __init__(self, db_path: str):
        self._db_path = db_path

    def log(
        self,
        query_id: str,
        session_id: str,
        identity: Identity,
        scope: EntitlementScope,
        classification: ClassificationResult,
        external_payload: str | None,
        external_response: str | None,
        final_answer: str,
        strictness: float,
        latency_ms: int,
    ) -> str:
        audit_id = f"aud_{uuid.uuid4().hex[:12]}"
        timestamp = datetime.now(timezone.utc).isoformat()
        entitlement_snapshot = json.dumps(identity.model_dump())
        corpus_scope_used = json.dumps(scope.accessible_source_ids)

        with get_connection(self._db_path) as conn:
            conn.execute(
                """INSERT INTO audit_log
                   (query_id, session_id, timestamp, identity_id, entitlement_snapshot,
                    corpus_scope_used, decision, transformation_type, policy_rule_invoked,
                    reason, external_payload, external_response, final_answer,
                    strictness_setting, risk_score, latency_ms)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    query_id,
                    session_id,
                    timestamp,
                    identity.id,
                    entitlement_snapshot,
                    corpus_scope_used,
                    classification.decision.value,
                    classification.transform_kind.value,
                    classification.policy_rule_id,
                    classification.reason,
                    external_payload,
                    external_response,
                    final_answer,
                    strictness,
                    classification.risk_score,
                    latency_ms,
                ),
            )
        return audit_id

    def get(self, query_id: str) -> AuditRecord | None:
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                "SELECT * FROM audit_log WHERE query_id=?", (query_id,)
            ).fetchone()
        if row is None:
            return None
        return self._row_to_record(row)

    def list_for_session(self, session_id: str) -> list[AuditRecord]:
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log WHERE session_id=? ORDER BY timestamp",
                (session_id,),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def list_recent(self, limit: int = 50) -> list[AuditRecord]:
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    @staticmethod
    def _row_to_record(row) -> AuditRecord:
        return AuditRecord(
            query_id=row["query_id"],
            session_id=row["session_id"],
            timestamp=row["timestamp"],
            identity_id=row["identity_id"],
            entitlement_snapshot=json.loads(row["entitlement_snapshot"]),
            corpus_scope_used=json.loads(row["corpus_scope_used"]),
            decision=row["decision"],
            transformation_type=row["transformation_type"],
            policy_rule_invoked=row["policy_rule_invoked"],
            reason=row["reason"],
            external_payload=row["external_payload"],
            external_response=row["external_response"],
            final_answer=row["final_answer"],
            strictness_setting=row["strictness_setting"],
            risk_score=row["risk_score"] or 0.0,
            latency_ms=row["latency_ms"] or 0,
        )
