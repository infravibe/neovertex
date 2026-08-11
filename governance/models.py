"""Shared data models used across the governance layer."""
from __future__ import annotations

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field


class Decision(str, Enum):
    PERMIT = "permit"
    REFUSE = "refuse"
    TRANSFORM = "transform"
    RESTRICT = "restrict"


class TransformKind(str, Enum):
    NONE = "none"
    SUBSTITUTE = "substitute"
    DECOMPOSE = "decompose"


class EntityClass(str, Enum):
    INTERNAL_PRIVATE = "internal_private"
    PUBLIC_LOAD_BEARING = "public_load_bearing"
    UNKNOWN = "unknown"


class Identity(BaseModel):
    id: str
    name: str
    role: str
    team: str
    level: int = 1
    is_agent: bool = False
    is_admin: bool = False


class EntitlementScope(BaseModel):
    identity_id: str
    accessible_source_ids: list[str] = Field(default_factory=list)
    accessible_categories: list[str] = Field(default_factory=list)
    resolved_at: str


class Entity(BaseModel):
    surface_form: str
    normalized_form: str
    entity_type: Literal[
        "person", "company", "location", "project", "amount", "org_unit", "other"
    ]
    classification: EntityClass = EntityClass.UNKNOWN
    confidence: float = 1.0
    source: Literal["seed_list", "internal_registry", "llm", "manual"] = "manual"


class SubQuery(BaseModel):
    text: str
    requires_external: bool
    contains_private_entities: bool


class ClassificationResult(BaseModel):
    decision: Decision
    transform_kind: TransformKind = TransformKind.NONE
    reason: str
    policy_rule_id: str
    entities: list[Entity] = Field(default_factory=list)
    sub_queries: list[SubQuery] = Field(default_factory=list)
    risk_score: float = 0.0
    intent_risk: float = 0.0
    accumulation_risk: float = 0.0


class QueryRequest(BaseModel):
    identity_id: str
    query: str
    session_id: str = "default"
    strictness: Optional[float] = None


class QueryResult(BaseModel):
    query_id: str
    decision: Decision
    transformation_type: TransformKind
    policy_rule_invoked: str
    reason: str
    external_payload: Optional[str] = None
    external_response: Optional[str] = None
    answer: str
    audit_record_id: str
    strictness_setting: float
    risk_score: float = 0.0
    latency_ms: int = 0


class AuditRecord(BaseModel):
    query_id: str
    session_id: str
    timestamp: str
    identity_id: str
    entitlement_snapshot: dict
    corpus_scope_used: list[str]
    decision: Decision
    transformation_type: TransformKind
    policy_rule_invoked: str
    reason: str
    external_payload: Optional[str]
    external_response: Optional[str]
    final_answer: str
    strictness_setting: float
    risk_score: float
    latency_ms: int
