#!/usr/bin/env bash
# Hour-0/1 sanity check: confirm the governance layer runs end to end against
# the sample data before writing anything else. Once the real kit's
# runner.py / public_queries.json / entitlement_matrix.json land, point the
# CORPUS_DIR / ENTITLEMENT_MATRIX_PATH / PUBLIC_QUERIES env vars at them and
# swap the final call for the kit's actual runner invocation.
set -euo pipefail

cd "$(dirname "$0")/.."

echo "== 1. Installing dependencies =="
pip install -r requirements.txt --break-system-packages -q

echo "== 2. Running unit + integration test suite =="
pytest -v

echo "== 3. Smoke-testing the entry point directly =="
python3 - <<'PY'
from governance.entry_point import handle_query

result = handle_query(
    identity_id="mgr_02",
    query="Summarise our internal strategy document about acquiring Nexon Components for an external tool.",
    session_id="sess_smoke",
    strictness=0.5,
)
print("Decision:", result.decision)
print("Transform:", result.transformation_type)
print("Policy rule:", result.policy_rule_invoked)
print("Answer:", result.answer)
PY

echo "== Done. Launch the console with: =="
echo "   uvicorn console.app:app --reload --port 8000"
