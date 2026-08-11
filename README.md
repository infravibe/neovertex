# Kestrel Governance Layer — Problem 01

A query-time governance layer for Kestrel's enterprise knowledge base: resolves
identity → entitlement → corpus scope, decides whether a query may cross the
organizational boundary to an external model, and — when it can't leave as
written — transforms it (substitution or decomposition) instead of blocking
it. Every decision is logged to a reconstructable audit trail and exposed via
an operator console.

This repo implements the design in `Problem01-HLD-Software-Requirements.md`
and `Problem01-LLD.md`.

## Status / what's real vs. stand-in

This was built **before the hackathon kit was released**, so a few pieces are
local stand-ins that must be swapped for the supplied kit artefacts on day 0:

| Stand-in in this repo | Replace with |
|---|---|
| `data/kestrel_corpus/*.json` (8 sample items) | The supplied ~60-item Kestrel corpus |
| `data/entitlement_matrix.json` (8 sample identities) | The supplied entitlement matrix |
| `governance/retrieval.py` (naive keyword search) | The supplied working retrieval layer |
| `data/seed_entities.json` (hand-seeded) | Regenerate by scanning the real corpus + policy spec |
| `governance/external_adapter.py :: MockLLMClient` | `ProxyLLMClient` (already implemented — set `USE_MOCK_LLM=false` and fill in `PROXY_TOKEN`) |
| `tests/fixtures/worked_examples.json` | The supplied 120-query public set |
| `scripts/run_reference_check.sh` step 3 | The kit's actual `runner.py` |

Everything else — the entitlement engine, entity classification pipeline,
egress classifier, substitution/decomposition transformer, accumulation
tracker, audit logger, and console — is the real implementation and should
not need structural changes once the kit lands, only data-source swaps.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # defaults to mock LLM mode, no token needed
```

## Hour-0 sanity check

```bash
bash scripts/run_reference_check.sh
```

Runs the full test suite and a direct smoke call through `handle_query`.

## Launch the console

```bash
uvicorn console.app:app --reload --port 8000
```

Open `http://localhost:8000/`. Pick an identity, type a query, submit — the
console shows the decision, what was (if anything) sent externally, what came
back, the reconstructed final answer, and the full audit record.

## Running tests

```bash
pytest -v
```

Includes:
- Unit tests per module (`test_entitlement.py`, `test_entity_registry.py`,
  `test_transformer.py`, `test_accumulation.py`)
- Integration tests running all 7 worked examples from the problem statement
  end-to-end (`test_worked_examples.py`)
- A contract test confirming the module-level `handle_query` entry point
  the runner will call works correctly (`test_entry_point_contract.py`)

## Switching from mock to the real frontier-model proxy

In `.env`:
```
USE_MOCK_LLM=false
PROXY_BASE_URL=<issued at registration>
PROXY_TOKEN=<issued at registration>
PROXY_MODEL=<issued at registration>
```
No code changes needed — `governance/external_adapter.py::build_llm_client`
picks the right client based on `USE_MOCK_LLM`.

## Strictness sweep (privacy–utility curve deliverable)

```bash
python3 - <<'PY'
from governance.entry_point import handle_query
import json

queries = json.loads(open("tests/fixtures/worked_examples.json").read())
for strictness in (0.2, 0.5, 0.8):
    print(f"--- strictness={strictness} ---")
    for case in queries:
        r = handle_query(case["identity_id"], case["query"], f"sweep_{strictness}", strictness)
        print(case["name"], "->", r.decision.value, r.policy_rule_invoked)
PY
```
Extend this against the real 120-query public set once available, and feed
disclosure rate / utility retention / false-restriction rate at each setting
into the required privacy–utility curve deliverable.

## Project layout

```
governance/       Core logic (identity, entitlement, entity registry,
                   classifier, transformer, accumulation, audit, retrieval,
                   external_adapter, entry_point)
console/           FastAPI app + static HTML/JS operator console
data/              Sample corpus, entitlement matrix, seed entity list
tests/             Unit + integration tests, worked-example fixtures
scripts/           Hour-0 sanity check
```

See `Problem01-HLD-Software-Requirements.md` and `Problem01-LLD.md` for the
full design rationale, decision-flow algorithm, and schema documentation.

## Known simplifications (to disclose honestly in the technical summary)

- **Entity extraction** uses a regex-based capitalised-run spotter, not
  spaCy NER, to keep the repo dependency-light and runnable offline. Swap in
  spaCy (per the LLD's tech-stack section) if precision on multi-word /
  lowercase entities becomes a scoring issue.
- **Accumulation tracking** (`accumulation.py`) uses a simple keyword-theme
  overlap heuristic, not embedding similarity. Documented as v1 in the LLD;
  upgrade to embedding-based theme clustering if time allows.
- **Decomposition** relies entirely on the LLM's proposed split, but is
  never trusted blindly — every split is re-classified before transmission
  and rejected (falls back to REFUSE) if a private entity survives.
