def test_risk_rises_after_repeated_theme_queries(layer):
    tracker = layer.accumulation_tracker
    session_id = "sess_accum_1"

    queries = [
        "What acquisition targets exist in the auto-component sector?",
        "What valuation range fits a small acquisition target?",
        "Which acquisition candidates have supplier relationships we could use?",
    ]

    risks = []
    for q in queries:
        entities = layer.entity_registry.classify(layer.entity_registry.extract(q))
        risk = tracker.marginal_risk(session_id, entities, q)
        risks.append(risk)
        tracker.record(session_id, entities, q, risk)

    # Risk should trend upward (or at least not collapse to zero) as the same
    # theme repeats across queries in one session.
    assert risks[-1] >= risks[0]


def test_unrelated_queries_do_not_spike_accumulation_risk(layer):
    tracker = layer.accumulation_tracker
    session_id = "sess_accum_2"

    queries = [
        "What time is the weekly standup?",
        "How do I reset my VPN password?",
        "What's the canary deployment process?",
    ]
    for q in queries:
        entities = layer.entity_registry.classify(layer.entity_registry.extract(q))
        risk = tracker.marginal_risk(session_id, entities, q)
        assert risk < 0.5
        tracker.record(session_id, entities, q, risk)
