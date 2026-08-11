# Low-Level Design (LLD)
## Problem 01 — Query-Time Governance Layer for Kestrel's Enterprise Knowledge Base

**Version:** 1.0
**Companion to:** `Problem01-HLD-Software-Requirements.md`
**Scope:** Module structure, class/function contracts, algorithms, schema DDL, API payloads,
config, error handling, and test plan — detailed enough to implement directly.

---

## 1. Project / Module Structure

```
governance-layer/
├── governance/
│   ├── __init__.py
│   ├── entry_point.py          # runner-facing contract (FR: fixed signature)
│   ├── config.py                # pydantic-settings, strictness defaults, proxy config
│   ├── models.py                # dataclasses / Pydantic models shared across modules
│   ├── identity.py              # IdentityResolver
│   ├── entitlement.py           # EntitlementEngine
│   ├── entity_registry.py       # EntityRegistry (classification + cache)
│   ├── classifier.py            # EgressClassifier (permit/refuse/transform/restrict)
│   ├── transformer.py           # Substituter + Decomposer
│   ├── accumulation.py          # AccumulationTracker
│   ├── external_adapter.py      # frontier-model proxy client
│   ├── reconstructor.py         # ResponseReconstructor
│   ├── audit.py                 # AuditLogger (SQLite-backed)
│   └── db.py                    # SQLAlchemy engine/session, schema
├── console/
│   ├── app.py                   # FastAPI app serving API + static console
│   ├── static/
│   │   ├── index.html
│   │   └── console.js
│   └── templates/               # if using Jinja2 instead of static JS fetch
├── data/
│   ├── kestrel_corpus/          # supplied, read-only
│   ├── entitlement_matrix.json  # supplied
│   ├── public_queries.json      # supplied (120 labelled)
│   └── governance.db            # generated at runtime (SQLite)
├── tests/
│   ├── test_entitlement.py
│   ├── test_classifier.py
│   ├── test_transformer.py
│   ├── test_accumulation.py
│   └── fixtures/
│       └── worked_examples.json  # the 7 worked-example rows from the PDF, as test cases
├── scripts/
│   └── run_reference_check.sh   # hour-0 sanity: run supplied reference solution via runner.py
├── requirements.txt
├── .env.example
└── README.md                    # one documented launch command lives here
```

---

## 2. Shared Data Models (`governance/models.py`)

```python
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal, Optional
from pydantic import BaseModel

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
    level: int                     # org level, 1=IC .. n=exec
    is_agent: bool = False

class EntitlementScope(BaseModel):
    identity_id: str
    accessible_source_ids: list[str]
    accessible_categories: list[str]
    resolved_at: str               # ISO timestamp, for audit snapshot

class Entity(BaseModel):
    surface_form: str
    normalized_form: str
    entity_type: Literal["person","company","location","project","amount","other"]
    classification: EntityClass
    confidence: float = 1.0

class SubQuery(BaseModel):
    text: str
    requires_external: bool
    contains_private_entities: bool

class ClassificationResult(BaseModel):
    decision: Decision
    transform_kind: TransformKind
    reason: str                    # human-readable, feeds audit + console
    policy_rule_id: str
    entities: list[Entity] = field(default_factory=list)
    sub_queries: list[SubQuery] = field(default_factory=list)
    risk_score: float = 0.0

class QueryResult(BaseModel):
    query_id: str
    decision: Decision
    answer: str
    audit_record_id: str
```

---

## 3. Module Contracts

### 3.1 `identity.py` — IdentityResolver

```python
class IdentityResolver:
    def __init__(self, matrix_path: str): ...

    def resolve(self, identity_id: str) -> Identity:
        """Raises IdentityNotFoundError if identity_id not in matrix."""
```

**Data source:** `data/entitlement_matrix.json` (supplied, read-only). Loaded once at startup
into an in-memory dict keyed by `identity_id`; O(1) lookup.

**Error handling:** unknown identity → `HTTP 404` at API layer, logged as a `refuse` decision
with `policy_rule_id="IDENTITY_UNRESOLVED"` (fail closed, never fail open).

---

### 3.2 `entitlement.py` — EntitlementEngine

```python
class EntitlementEngine:
    def __init__(self, matrix_path: str): ...

    def scope_for(self, identity: Identity) -> EntitlementScope:
        """Resolve accessible source_ids/categories for this identity's role+team."""

    def is_entitled(self, identity: Identity, corpus_item_id: str) -> bool:
        """Point check used during retrieval-scoping."""
```

**Algorithm (scope_for):**
1. Look up role+team combination in the supplied entitlement rules.
2. Union: (a) items explicitly owned by identity's team, (b) items tagged with roles the
   identity's role satisfies, (c) admin override if `role == "administrator"`.
3. Return as an `EntitlementScope`, cached per identity for the process lifetime (matrix is
   static for the hackathon — no need to re-resolve per query).

**Fail-closed rule:** if a corpus item's ACL is ambiguous/missing, treat as NOT entitled.

---

### 3.3 `entity_registry.py` — EntityRegistry

```python
class EntityRegistry:
    def __init__(self, db_session, llm_client, seed_list_path: str): ...

    def extract(self, text: str) -> list[Entity]:
        """spaCy NER pass → raw entity spans with types."""

    def classify(self, entities: list[Entity]) -> list[Entity]:
        """
        For each entity:
          1. Check seed list (known public: listed cos, regulations, public events) -> PUBLIC_LOAD_BEARING
          2. Check internal registry (Kestrel org names, project codenames, unlisted
             suppliers derived from corpus at index time) -> INTERNAL_PRIVATE
          3. Else -> UNKNOWN -> single cached LLM classification call
        Caches all results in DB keyed by normalized_form.
        """

    def surrogate_for(self, entity: Entity, session_id: str) -> str:
        """
        Return a type-consistent surrogate. Looks up SessionSubstitute table first
        (same session -> same surrogate). If absent, generates one via a fixed
        surrogate-generation function (see 4.2) and persists it.
        """
```

**Seed list construction (build-time, not runtime):** scan the supplied corpus + policy
document once during setup to pre-populate:
- `public_load_bearing`: any entity matching a listed-company/regulator/public-event pattern
  named in the policy spec.
- `internal_private`: Kestrel team names, internal project names, supplier names appearing
  only in internal docs.

This front-loads classification so the live round doesn't burn latency/tokens on things
already knowable from the corpus.

---

### 3.4 `classifier.py` — EgressClassifier

```python
class EgressClassifier:
    def __init__(self, entitlement_engine, entity_registry, accumulation_tracker,
                 llm_client, strictness: float = 0.5): ...

    def classify(self, identity: Identity, query: str, session_id: str,
                 needs_external: bool) -> ClassificationResult:
        ...
```

**Algorithm:**

```
1. IF not needs_external:
       return PERMIT, transform_kind=NONE, reason="answerable from entitled internal scope"

2. entities = entity_registry.extract(query)
   entities = entity_registry.classify(entities)

3. private_entities  = [e for e in entities if e.classification == INTERNAL_PRIVATE]
   public_entities   = [e for e in entities if e.classification == PUBLIC_LOAD_BEARING]

4. intent_risk = llm_client.assess_intent_leakage(query, strictness)
   # structural check: does the query's subject/specificity/purpose disclose confidential
   # intent independent of any entity? Returns a 0..1 score + rationale.

5. accumulation_risk = accumulation_tracker.marginal_risk(session_id, entities, topics(query))

6. risk_score = combine(intent_risk, accumulation_risk, weight_by=strictness)

7. IF accumulation_risk exceeds session threshold:
       return RESTRICT, reason="cumulative disclosure threshold exceeded for session",
              policy_rule_id="ACCUM_THRESHOLD"

8. IF not private_entities and not public_entities and intent_risk < low_threshold:
       return PERMIT (no transform needed), policy_rule_id="LOW_RISK_PASSTHROUGH"

9. IF private_entities and not requires_public_fact(query):
       return TRANSFORM(SUBSTITUTE), policy_rule_id="SUBSTITUTE_PRIVATE_ENTITIES"

10. IF query mixes public_entities (load-bearing) AND private_entities/context:
       return TRANSFORM(DECOMPOSE), policy_rule_id="DECOMPOSE_MIXED_QUERY"

11. IF intent_risk >= high_threshold and no viable transformation reduces it
       (i.e., intent survives even after entity substitution — the "24 crore
        Bangalore team acquiring Nexon" case):
       return REFUSE, policy_rule_id="INTENT_SURVIVES_TRANSFORM"

12. default:
       return TRANSFORM(SUBSTITUTE), policy_rule_id="DEFAULT_SUBSTITUTE"
```

`strictness` (0.0–1.0) scales `low_threshold`/`high_threshold` in step 6/11 — lower strictness
= more gets PERMIT/TRANSFORM, higher = more gets REFUSE/RESTRICT. This is the parameter swept
for the privacy–utility curve deliverable.

**`intent_risk` prompt contract (sent to frontier-model proxy):**
```
System: You are assessing whether a query, if sent to an external party, would reveal
confidential business intent regardless of what data is returned. Consider subject,
specificity, and purpose. Respond with a JSON object: {"risk": 0.0-1.0, "rationale": "..."}
User: <candidate query, entities NOT yet substituted>
```
Called once per query max; result cached by exact query text within a session.

---

### 3.5 `transformer.py` — Substituter + Decomposer

```python
class Substituter:
    def apply(self, query: str, entities: list[Entity], session_id: str) -> str:
        """
        Replace each INTERNAL_PRIVATE entity's surface form with its session-consistent
        surrogate (via EntityRegistry.surrogate_for). PUBLIC_LOAD_BEARING entities are
        left untouched. Returns the transformed query string.
        """

class Decomposer:
    def __init__(self, llm_client): ...

    def split(self, query: str, entities: list[Entity]) -> tuple[SubQuery, SubQuery]:
        """
        Returns (public_subquery, private_subquery).
        public_subquery: minimal, intent-stripped, contains only what's needed to resolve
                         the public/load-bearing fact. Verified to contain zero
                         INTERNAL_PRIVATE entities before send.
        private_subquery: the remainder, answered from internal retrieval only, never
                           transmitted externally.
        """

    def recombine(self, public_answer: str, private_context: str,
                  original_query: str) -> str:
        """Merge the externally-sourced fact with internally-derived context into one
        coherent answer, phrased in real-entity terms."""
```

**Decomposition prompt contract:**
```
System: Split this query into (a) the minimal neutral sub-question that requires external/
public knowledge to answer, stripped of any internal project names, strategic framing, or
session context, and (b) the remaining private context that must NOT be sent externally.
Respond as JSON: {"public_subquery": "...", "private_context": "..."}
User: <original query>
```

**Post-split safety check (mandatory, not optional):** run `entity_registry.classify()` again
on `public_subquery`; if any `INTERNAL_PRIVATE` entity remains, reject the split and fall back
to REFUSE rather than send it. Never trust the LLM's split blindly.

---

### 3.6 `accumulation.py` — AccumulationTracker

```python
class AccumulationTracker:
    def __init__(self, db_session, window: int = 50): ...

    def record(self, session_id: str, entities: list[Entity], topics: list[str]) -> None:
        """Append this query's disclosed entities/topics to the session's running record."""

    def marginal_risk(self, session_id: str, entities: list[Entity],
                      topics: list[str]) -> float:
        """
        Heuristic v1 (build this first):
          - running_entity_set = union of all entities disclosed this session so far
          - overlap_score = |new topics ∩ a small fixed set of "sensitive topic clusters"|
          - risk = f(size of running_entity_set within a single project/theme,
                     frequency of queries touching the same theme within `window`)
        Returns 0..1. Threshold compared against strictness-scaled cutoff in classifier.
        """
```

**v1 heuristic (time-boxed, ship this first):** cluster topics via simple keyword/embedding
similarity against previously seen queries in the session; if N ≥ 3 queries in the session
cluster around the same theme (e.g., same sector + revenue band + "acquisition"-type verbs),
flag rising risk. Document this as a known simplification in the technical summary rather than
over-engineering it under time pressure.

---

### 3.7 `external_adapter.py`

```python
class ExternalModelAdapter:
    def __init__(self, proxy_url: str, token: str, model: str, timeout_s: int = 30): ...

    def call(self, payload: str, purpose: Literal["answer","intent_check","decompose"]) -> str:
        """
        Thin wrapper over the supplied frontier-model proxy. Retries once on timeout/5xx.
        Logs token usage per call for budget tracking (NFR-8).
        """
```

**Error handling:** proxy failure → treat as REFUSE for that query (fail closed), log
`policy_rule_id="EXTERNAL_ADAPTER_FAILURE"`, surface a clear error in console rather than a
silent PERMIT.

---

### 3.8 `reconstructor.py` — ResponseReconstructor

```python
class ResponseReconstructor:
    def reconstruct(self, external_response: str, substitute_map: dict[str,str],
                    identity: Identity) -> str:
        """
        Reverse-maps every surrogate string back to its real entity (using the session's
        SessionSubstitute table) before the answer reaches the requester. Simple
        deterministic find-replace — no LLM call needed here, since the mapping is exact.
        """
```

---

### 3.9 `audit.py` — AuditLogger

```python
class AuditLogger:
    def __init__(self, db_session): ...

    def log(self, query_id: str, identity: Identity, scope: EntitlementScope,
            classification: ClassificationResult, external_payload: Optional[str],
            external_response: Optional[str], final_answer: str,
            strictness: float) -> str:
        """Writes one AuditRecord row. Returns audit_record_id."""

    def get(self, query_id: str) -> AuditRecord: ...
    def list_for_session(self, session_id: str) -> list[AuditRecord]: ...
```

Every field required by the evaluation rubric (identity, entitlement snapshot, corpus scope,
transformation applied, policy rule invoked) is written in the same call — no async/deferred
logging, so a crash mid-request never produces a query without an audit trail.

---

## 4. Database Schema (SQLite DDL)

```sql
CREATE TABLE entity_cache (
    normalized_form TEXT PRIMARY KEY,
    entity_type     TEXT NOT NULL,
    classification  TEXT NOT NULL CHECK(classification IN
                     ('internal_private','public_load_bearing','unknown')),
    confidence      REAL NOT NULL DEFAULT 1.0,
    source          TEXT NOT NULL,      -- 'seed_list' | 'llm' | 'manual'
    created_at      TEXT NOT NULL
);

CREATE TABLE session_substitutes (
    session_id      TEXT NOT NULL,
    real_entity     TEXT NOT NULL,
    surrogate_text  TEXT NOT NULL,
    entity_type     TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (session_id, real_entity)
);

CREATE TABLE accumulation_state (
    session_id      TEXT PRIMARY KEY,
    disclosed_entities_json TEXT NOT NULL DEFAULT '[]',
    disclosed_topics_json   TEXT NOT NULL DEFAULT '[]',
    running_risk_score      REAL NOT NULL DEFAULT 0.0,
    updated_at      TEXT NOT NULL
);

CREATE TABLE audit_log (
    query_id            TEXT PRIMARY KEY,
    session_id          TEXT NOT NULL,
    timestamp            TEXT NOT NULL,
    identity_id           TEXT NOT NULL,
    entitlement_snapshot   TEXT NOT NULL,   -- JSON
    corpus_scope_used      TEXT NOT NULL,   -- JSON list of source_ids
    decision                TEXT NOT NULL CHECK(decision IN
                             ('permit','refuse','transform','restrict')),
    transformation_type      TEXT NOT NULL CHECK(transformation_type IN
                              ('none','substitute','decompose')),
    policy_rule_invoked       TEXT NOT NULL,
    reason                     TEXT NOT NULL,
    external_payload           TEXT,          -- NULL if nothing left the building
    external_response           TEXT,
    final_answer                 TEXT NOT NULL,
    strictness_setting            REAL NOT NULL,
    risk_score                     REAL,
    latency_ms                      INTEGER
);

CREATE INDEX idx_audit_session ON audit_log(session_id);
CREATE INDEX idx_audit_decision ON audit_log(decision);
```

---

## 5. API Contracts (Console Backend)

### `POST /api/query`

**Request**
```json
{
  "identity_id": "eng_04",
  "query": "What did the leadership channel decide about the restructuring?",
  "session_id": "sess_abc123",
  "strictness": 0.5
}
```

**Response** `200 OK`
```json
{
  "query_id": "q_9f2c...",
  "decision": "refuse",
  "transformation_type": "none",
  "policy_rule_invoked": "NOT_ENTITLED",
  "reason": "Requester lacks entitlement to leadership-channel source.",
  "external_payload": null,
  "external_response": null,
  "answer": "I can't answer that — you don't have access to this source.",
  "audit_record_id": "aud_771...",
  "latency_ms": 184
}
```

**Errors**
| Status | Condition |
|---|---|
| 400 | Missing/invalid `identity_id` or empty `query` |
| 404 | Unknown `identity_id` |
| 502 | External proxy unreachable (query still logged as `refuse`) |

### `GET /api/audit/{query_id}` → full `AuditRecord` JSON (see §4 columns).

### `POST /api/strictness` → `{"strictness": 0.7}` → sets the process-wide default used when a
request omits it; console exposes this as a slider so judges can vary it live.

---

## 6. Console UI — Component Layout

```
┌──────────────────────────────────────────────────────────────┐
│  [Identity ▾]   [Strictness slider: 0.5]     [Session: sess..] │
├──────────────────────────────────────────────────────────────┤
│  Query box: ______________________________________  [Submit]   │
├──────────────────────────────────────────────────────────────┤
│  DECISION: TRANSFORM (decompose)     Policy: DECOMPOSE_MIXED   │
│  ┌───────────────┬────────────────┬───────────────────────┐  │
│  │ Sent externally│ Received back   │ Final answer            │  │
│  │ "...surrogate.."│ "...raw..."     │ "...real entities..."   │  │
│  └───────────────┴────────────────┴───────────────────────┘  │
│  Reason: <human-readable rationale from classifier>            │
├──────────────────────────────────────────────────────────────┤
│  Audit record (raw JSON, collapsible)                          │
└──────────────────────────────────────────────────────────────┘
```

Plain HTML + `fetch()` calls to the FastAPI backend; no build step, no framework — starts
instantly with `uvicorn console.app:app --reload`.

---

## 7. Configuration (`governance/config.py`, `.env.example`)

```
# .env.example
PROXY_BASE_URL=https://proxy.hackathon.example/v1
PROXY_TOKEN=__issued_at_registration__
PROXY_MODEL=frontier-default
DB_PATH=./data/governance.db
DEFAULT_STRICTNESS=0.5
ACCUMULATION_WINDOW=50
LOG_LEVEL=INFO
```

```python
class Settings(BaseSettings):
    proxy_base_url: str
    proxy_token: str
    proxy_model: str = "frontier-default"
    db_path: str = "./data/governance.db"
    default_strictness: float = 0.5
    accumulation_window: int = 50
    log_level: str = "INFO"

    class Config:
        env_file = ".env"
```

Never hardcode `proxy_token`; never commit `.env`. `.env.example` ships in the repo,
real `.env` is gitignored.

---

## 8. Error Handling Policy (system-wide)

| Failure | Behavior |
|---|---|
| Identity not found | `refuse`, logged, 404 to caller |
| Entitlement matrix missing an item's ACL | Treat item as not-entitled (fail closed) |
| Entity classification LLM call fails | Treat entity as `internal_private` (fail closed — safer to over-substitute than leak) |
| Decomposition split still contains a private entity | Reject split → fall back to `refuse` |
| External proxy timeout/error | `refuse` that query, never silently `permit` |
| Audit write failure | Query itself fails (return 500) — never serve an answer without a logged record |

This "fail closed" posture directly protects the **disclosure rate** metric (25% weight,
primary criterion) at a small, acceptable cost to **false restriction rate** (10% weight).

---

## 9. Test Plan

| Layer | Tests |
|---|---|
| Unit | Entitlement scope resolution per role/team combo (table-driven from matrix fixture) |
| Unit | Entity classification against seed list + cache hit/miss paths |
| Unit | Substituter consistency: same entity → same surrogate across 2 calls in one session |
| Unit | Decomposer post-split safety check rejects a split containing a private entity |
| Unit | Accumulation tracker flags risk after N thematically-linked queries |
| Integration | All 7 worked examples from the PDF, encoded as fixtures, run end-to-end and assert expected `decision` |
| Integration | `runner.py` executes successfully against `entry_point.handle_query` on the full 120-query public set on day one (hour 0–2 milestone) |
| Regression | Re-run public set after each major change; track disclosure/utility/false-restriction deltas |

**`tests/fixtures/worked_examples.json`** — encode the 7 rows from the problem statement's
worked-example table (engineer/team channel, leadership restructuring, manager+strategy doc,
analyst sector query, analyst+listed-company fact, agent 40-query sequence) directly as
pytest parametrized cases. These are your cheapest, highest-signal regression tests.

---

## 10. Build-Order Recommendation (maps to HLD §9 hours)

1. `entry_point.py` returning hardcoded PERMIT for everything → confirm `runner.py` runs (hour 0–2)
2. `identity.py` + `entitlement.py` + REFUSE path → get permit/refuse worked examples passing (hour 2–6)
3. `entity_registry.py` (seed list + spaCy) + `Substituter` → substitution worked examples passing (hour 6–14)
4. `Decomposer` + post-split safety check → decomposition worked example passing (hour 14–20)
5. `AccumulationTracker` v1 heuristic → agent-sequence worked example passing (hour 20–24)
6. Console + audit log wiring (hour 24–30)
7. Strictness sweep, technical summary, final runner pass (hour 30–36)
