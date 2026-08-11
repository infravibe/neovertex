"""Confirms the module-level `handle_query` function -- the one the kit's
runner.py will import and call -- works end to end with default settings.

NOTE: once the real evaluation kit ships, its runner.py may specify a
different exact signature/file path. If so, update `governance/entry_point.py`
to match (see the module docstring there) and this test alongside it.
"""
from governance.models import Decision, QueryResult


def test_module_level_handle_query_returns_valid_result(monkeypatch, tmp_path):
    import governance.entry_point as ep
    from governance.config import Settings

    monkeypatch.setattr(
        ep,
        "get_settings",
        lambda: Settings(
            db_path=str(tmp_path / "contract_test.db"),
            use_mock_llm=True,
        ),
    )
    ep._layer = None  # reset singleton so it picks up the patched settings

    result = ep.handle_query(
        identity_id="eng_04",
        query="What was decided about the deployment issue in our team channel?",
        session_id="sess_contract",
        strictness=0.5,
    )
    assert isinstance(result, QueryResult)
    assert result.decision in list(Decision)
    assert result.audit_record_id
