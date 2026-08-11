import pytest

from governance.models import Entity, EntityClass
from governance.transformer import Decomposer, DecompositionError, Substituter


def test_substituter_replaces_private_entity(layer):
    entities = layer.entity_registry.extract("Nexon Components revenue update")
    entities = layer.entity_registry.classify(entities)
    sub = Substituter(layer.entity_registry)
    result = sub.apply("Nexon Components revenue update", entities, "sess_sub_1")
    assert "Nexon Components" not in result


def test_substituter_leaves_public_entity_untouched(layer):
    query = "Filed under SEBI regulations for Nexon Components"
    entities = layer.entity_registry.extract(query)
    entities = layer.entity_registry.classify(entities)
    sub = Substituter(layer.entity_registry)
    result = sub.apply(query, entities, "sess_sub_2")
    assert "SEBI" in result
    assert "Nexon Components" not in result


def test_decomposer_rejects_split_leaking_private_entity(layer):
    """If the (mocked) LLM's proposed public sub-query still names a private
    entity, the decomposer must refuse to use it rather than send it."""

    class LeakyLLM:
        def decompose(self, query):
            return {
                "public_subquery": "What is Nexon Components' public filing status?",
                "private_context": query,
            }

    decomposer = Decomposer(LeakyLLM(), layer.entity_registry)
    entities = layer.entity_registry.classify(
        layer.entity_registry.extract("Nexon Components acquisition context")
    )
    with pytest.raises(DecompositionError):
        decomposer.split("Nexon Components acquisition context", entities)


def test_decomposer_accepts_clean_split(layer):
    class CleanLLM:
        def decompose(self, query):
            return {
                "public_subquery": "What stake purchases were disclosed under SEBI filings last quarter?",
                "private_context": "in relation to our internal acquisition review",
            }

    decomposer = Decomposer(CleanLLM(), layer.entity_registry)
    entities = []
    public_sq, private_sq = decomposer.split("original query", entities)
    assert "SEBI" in public_sq.text
    assert private_sq.contains_private_entities
