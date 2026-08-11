from governance.models import EntityClass


def test_seed_list_classifies_known_private_entity(layer):
    entities = layer.entity_registry.extract("What did Nexon Components report?")
    entities = layer.entity_registry.classify(entities)
    nexon = next(e for e in entities if "nexon" in e.normalized_form)
    assert nexon.classification == EntityClass.INTERNAL_PRIVATE
    assert nexon.source == "seed_list"


def test_seed_list_classifies_known_public_entity(layer):
    entities = layer.entity_registry.extract("Is this filed under SEBI regulations?")
    entities = layer.entity_registry.classify(entities)
    sebi = [e for e in entities if "sebi" in e.normalized_form]
    assert sebi and sebi[0].classification == EntityClass.PUBLIC_LOAD_BEARING


def test_surrogate_is_consistent_within_session(layer):
    entities = layer.entity_registry.extract("Nexon Components revenue update")
    entities = layer.entity_registry.classify(entities)
    nexon = next(e for e in entities if "nexon" in e.normalized_form)

    first = layer.entity_registry.surrogate_for(nexon, "sess_1")
    second = layer.entity_registry.surrogate_for(nexon, "sess_1")
    assert first == second


def test_surrogate_can_differ_across_sessions(layer):
    entities = layer.entity_registry.extract("Nexon Components revenue update")
    entities = layer.entity_registry.classify(entities)
    nexon = next(e for e in entities if "nexon" in e.normalized_form)

    layer.entity_registry.surrogate_for(nexon, "sess_a")
    # Different session is allowed to reuse the same pool position independently;
    # what matters is within-session consistency, asserted above.
    surrogate_b = layer.entity_registry.surrogate_for(nexon, "sess_b")
    assert surrogate_b  # non-empty, generated independently
