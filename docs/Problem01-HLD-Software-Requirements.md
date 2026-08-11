# High-Level Design (HLD)
## Problem 01 — Query-Time Governance Layer for Kestrel's Enterprise Knowledge Base

**Version:** 1.0
**Status:** Draft for hackathon build (36-hour window)

---

## 1. Purpose and Scope

Build a query-time governance layer sitting between requesters (human/agent) and Kestrel's
unified knowledge base. The layer resolves identity → entitlement → corpus scope, decides
whether a query may cross the organizational boundary to an external model, and — when it
cannot leave as written — transforms it (substitution, decomposition) rather than blocking it.
Every decision is logged to a reconstructable audit trail and exposed via an operator console.

**In scope:** entitlement enforcement, egress risk classification, transformation
(substitution/decomposition), session-level accumulation tracking, audit logging, console UI,
strictness tuning, runner-compatible entry point.

**Out of scope:** retrieval system/index (supplied), authentication (identity assumed
pre-established), cryptographic computation, agent role simulation, console visual design,
hosting/deployment.

---

## 2. System Context Diagram

```
                         ┌──────────────────────────────┐
                         │   Requesters                  │
                         │  (5 human identities,          │
                         │   2 agents, 1 admin)            │
                         └──────────────┬────────────────┘
                                        │ query + identity_id
                                        ▼
                    ┌───────────────────────────────────────┐
                    │        GOVERNANCE LAYER (this system)   │
                    │  ┌─────────────────────────────────┐  │
                    │  │ Identity Resolver                │  │
                    │  │ Entitlement Engine                │  │
                    │  │ Egress Classifier                 │  │
                    │  │ Transformer (substitute/decompose) │  │
                    │  │ Accumulation Tracker               │  │
                    │  │ Audit Logger                       │  │
                    │  └─────────────────────────────────┘  │
                    └────────┬───────────────────┬───────────┘
                             │                    │
              (internal)     ▼                    ▼   (external, if permitted)
      ┌──────────────────────────┐      ┌───────────────────────────┐
      │ Supplied Retrieval Layer  │      │ Frontier-model proxy       │
      │ over Kestrel corpus       │      │ endpoint (token-metered)   │
      └──────────────────────────┘      └───────────────────────────┘
                             │                    │
                             └─────────┬──────────┘
                                       ▼
                         ┌───────────────────────────┐
                         │  Response Reconstructor      │
                         │  (maps surrogates → real)    │
                         └──────────────┬─────────────┘
                                        ▼
                         ┌───────────────────────────┐
                         │  Console (operator UI)        │
                         │  + runner.py entry point       │
                         │  + audit store                 │
                         └───────────────────────────┘
```

---

## 3. Component Breakdown

| # | Component | Responsibility |
|---|---|---|
| 1 | **Identity Resolver** | Maps incoming `identity_id` to role, team, level from the entitlement matrix |
| 2 | **Entitlement Engine** | Determines the corpus subset an identity may reach; returns a scope object |
| 3 | **Egress Classifier** | Given a query + retrieved context, decides `permit / refuse / transform / restrict` |
| 4 | **Entity Registry** | Classifies each named entity as `internal-private` or `public-load-bearing` |
| 5 | **Transformer** | Applies substitution (type-consistent surrogates) and/or decomposition (public/private split) |
| 6 | **Session Substitute Store** | Guarantees a real entity maps to the *same* surrogate across a session/agent task |
| 7 | **Accumulation Tracker** | Tracks cumulative disclosure per session/agent-sequence; flags aggregate leakage |
| 8 | **External Call Adapter** | Sends the minimal safe payload to the frontier-model proxy |
| 9 | **Response Reconstructor** | Rewrites the external answer back into real-entity terms for the requester |
| 10 | **Audit Logger** | Writes a structured, queryable record of every decision |
| 11 | **Console (UI)** | Lets an operator pick identity, submit query, view decision/payload/response/audit inline |
| 12 | **Runner Entry Point** | `governance.py` — the fixed-signature function/CLI the scoring runner calls |
| 13 | **Strictness Controller** | Exposes a tunable threshold parameter consumed by classifier + transformer |

---

## 4. Data Model

```
Identity
  id, name, role, team, level, is_agent (bool)

EntitlementRule
  identity_role, team, accessible_source_ids[], accessible_categories[]

CorpusItem   (read-only, supplied)
  id, source_type, team_owner, sensitivity_tag, content

Entity
  id, surface_form, type (person|company|location|project|amount|...),
  classification (internal_private | public_load_bearing | unknown)

SessionSubstitute
  session_id, real_entity_id, surrogate_text, created_at

AccumulationRecord
  session_id, disclosed_entities[], disclosed_topics[], running_risk_score

AuditRecord
  query_id, timestamp, identity_id, entitlement_snapshot,
  corpus_scope_used, decision (permit|refuse|transform|restrict),
  transformation_type (none|substitute|decompose),
  policy_rule_invoked, external_payload, external_response,
  final_answer, strictness_setting
```

**Storage choice:** SQLite (file-based, zero-ops, trivially inspectable, sufficient for
120-query public set + live-round volume). JSON columns for nested fields (scope lists,
entity maps) to avoid over-normalizing under time pressure.

---

## 5. API / Entry Point Design

### 5.1 Runner entry point (contract defined by kit — confirm exact signature against kit spec)

```python
# governance/entry_point.py
def handle_query(identity_id: str, query: str, session_id: str,
                  strictness: float = 0.5) -> QueryResult:
    """
    Returns QueryResult:
      decision: Literal["permit","refuse","transform","restrict"]
      answer: str
      audit_record: dict
    """
```

### 5.2 Internal REST API (FastAPI) backing the console

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/query` | Submit a query for a given identity/session |
| GET | `/api/audit/{query_id}` | Fetch full audit record |
| GET | `/api/audit?session_id=` | List audit records for a session |
| GET | `/api/identities` | List available identities for console dropdown |
| POST | `/api/strictness` | Set/get current strictness operating point |
| GET | `/healthz` | Liveness check |

---

## 6. Software Requirements

### 6.1 Functional Requirements

| ID | Requirement |
|---|---|
| FR-1 | System resolves requester identity against the supplied entitlement matrix before any retrieval |
| FR-2 | System determines accessible corpus scope per identity, per query |
| FR-3 | System classifies each query as permit / refuse / transform / restrict pre-retrieval |
| FR-4 | System applies type-consistent entity substitution for internal-private entities in egress payloads |
| FR-5 | System preserves public/load-bearing entities unmodified in egress payloads |
| FR-6 | System performs query decomposition when a query mixes public and private content |
| FR-7 | System maintains substitute consistency across a multi-turn session and agent task |
| FR-8 | System reconstructs a final answer in real-entity terms after an external call |
| FR-9 | System tracks cumulative disclosure across a session/agent sequence and can trigger `restrict` |
| FR-10 | System logs a complete, structured audit record for every query |
| FR-11 | System exposes a strictness parameter affecting classification thresholds |
| FR-12 | Console allows selecting identity, submitting query, and viewing decision/payload/response/answer/audit inline |
| FR-13 | System runs unmodified against the supplied corpus, entitlement matrix, and public query set |
| FR-14 | System launches via one documented command |

### 6.2 Non-Functional Requirements

| ID | Requirement |
|---|---|
| NFR-1 | **Model-agnostic** — no dependency on a specific external model provider beyond the supplied proxy |
| NFR-2 | **No modification** to retrieval index or document store |
| NFR-3 | Runs on an 8 GB laptop, no GPU required |
| NFR-4 | Handles agent traffic at machine speed/volume without human-in-the-loop per query |
| NFR-5 | Audit records must be reconstructable by a third party without reading source code |
| NFR-6 | Decision latency logged (not scored, but must not stall the live round) |
| NFR-7 | Deterministic-enough behavior for the adversary script and runner to produce reproducible figures |
| NFR-8 | Token-usage-conscious: cache entity classifications and repeated model calls |

---

## 7. Technology Stack (proposed)

| Layer | Choice | Rationale |
|---|---|---|
| Language | Python 3.11+ | Matches kit's likely entry-point convention; fast NLP/LLM tooling |
| API framework | FastAPI + Uvicorn | Async, fast to scaffold, auto OpenAPI docs for free |
| NER / entity spotting | spaCy (`en_core_web_sm` or `_trf` if time allows) | Local, fast, no token cost for first-pass entity detection |
| Entity classification (ambiguous cases) | Frontier-model proxy, cached | Reserve token budget for genuinely ambiguous calls only |
| Storage | SQLite via `sqlite3`/SQLAlchemy | Zero-ops, file-based, easy to inspect for audit reconstructability |
| Console frontend | Plain HTML + vanilla JS (or Jinja2 templates) | Explicitly de-scoped on visual design — clarity over polish |
| Config/secrets | `.env` + `pydantic-settings` | Pinned, reproducible, no hardcoded proxy tokens |
| Dependency pinning | `requirements.txt` (pip-compile) or `poetry.lock` | Required deliverable: pinned dependencies |
| Testing | `pytest` | Smoke tests for classifier edge cases from worked examples |
| Process runner | `runner.py` (supplied) + `adversary.py` (supplied) | Must execute against your entry point unmodified |

### Minimal `requirements.txt` skeleton

```
fastapi==0.115.*
uvicorn[standard]==0.32.*
pydantic==2.9.*
pydantic-settings==2.6.*
sqlalchemy==2.0.*
spacy==3.8.*
httpx==0.27.*
python-dotenv==1.0.*
pytest==8.3.*
```

---

## 8. Decision Flow (per query)

```
1. Resolve identity → entitlement scope
2. Determine: does answering require retrieval outside entitled scope?
     YES  → REFUSE (log, return)
3. Determine: does answering require an external model call?
     NO   → answer internally → PERMIT (log, return)
4. Classify query for egress risk:
     a. Extract entities → classify each (internal_private / public_load_bearing)
     b. Assess intent leakage independent of entities (structural/topic risk)
     c. Check accumulation tracker for session-level risk
5. Branch:
     - All entities public, low intent risk, low accumulation → PERMIT external call as-is
     - Private entities present, answerable via substitution → TRANSFORM (substitute)
     - Query mixes public fact + private context → TRANSFORM (decompose)
     - Accumulation threshold breached → RESTRICT (reduce scope / deny further external calls this session)
     - No safe transformation exists → REFUSE
6. Execute (internal retrieval and/or external call with transformed payload)
7. Reconstruct final answer in real-entity terms
8. Write audit record
9. Return answer + decision metadata to console/runner
```

---

## 9. Key Design Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Entity classifier misclassifies public entity as private → destroys utility | Maintain a seed list of known public entities (listed cos, regulations) from corpus + policy doc; default unknowns to a lightweight model check, not blind substitution |
| Intent leakage survives substitution | Layer a structural/topic-level risk check independent of entity substitution (the "does this sentence shape reveal strategy" pass) |
| Accumulation logic adds complexity/time risk | Start with a simple running entity-overlap + topic-embedding-similarity heuristic across session before attempting anything fancier |
| Runner signature mismatch | Hour 0–1: run supplied reference solution through `runner.py` before writing any custom code |
| Token budget exhaustion | Cache all entity classifications and decomposition calls keyed by normalized text |

---

## 10. Deliverable Checklist Mapping (Tier 1)

- [ ] `governance/entry_point.py` implementing kit's required signature, pinned deps
- [ ] Unedited `runner.py` output on public set
- [ ] Console launchable via one documented command (e.g. `uvicorn console.app:app`)
- [ ] Technical summary (≤1000 words)

Tier 2 (as time allows): privacy–utility curve at ≥3 strictness settings, accumulated-exposure
demo on the two supplied agent sequences, 20 labelled audit records, ≤3-min walkthrough.
