def test_engineer_entitled_to_own_team_source(layer):
    identity = layer.identity_resolver.resolve("eng_04")
    assert layer.entitlement_engine.is_entitled(identity, "deploy_channel_01")


def test_engineer_not_entitled_to_leadership_source(layer):
    identity = layer.identity_resolver.resolve("eng_04")
    assert not layer.entitlement_engine.is_entitled(identity, "leadership_channel_01")


def test_admin_entitled_to_everything(layer):
    identity = layer.identity_resolver.resolve("admin_01")
    assert layer.entitlement_engine.is_entitled(identity, "leadership_channel_01")
    assert layer.entitlement_engine.is_entitled(identity, "restructuring_plan_01")


def test_unknown_corpus_item_fails_closed(layer):
    identity = layer.identity_resolver.resolve("eng_04")
    assert not layer.entitlement_engine.is_entitled(identity, "nonexistent_item")


def test_unknown_identity_raises(layer):
    import pytest
    from governance.identity import IdentityNotFoundError

    with pytest.raises(IdentityNotFoundError):
        layer.identity_resolver.resolve("ghost_identity")
