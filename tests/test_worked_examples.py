import json
from pathlib import Path

import pytest

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "worked_examples.json").read_text()
)


@pytest.mark.parametrize("case", FIXTURES, ids=[c["name"] for c in FIXTURES])
def test_worked_example(layer, case):
    result = layer.handle_query(
        identity_id=case["identity_id"],
        query=case["query"],
        session_id=f"sess_{case['name']}",
        strictness=0.5,
    )
    assert result.decision.value == case["expected_decision"], (
        f"{case['name']}: expected {case['expected_decision']}, got "
        f"{result.decision.value} (reason: {result.reason})"
    )
    # Every decision must carry a retrievable audit record -- non-negotiable
    # per the constraints (audit reconstructability, 15% weight).
    audit = layer.audit_logger.get(result.query_id)
    assert audit is not None
    assert audit.policy_rule_invoked == result.policy_rule_invoked
