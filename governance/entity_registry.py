"""Entity extraction + classification (internal_private vs public_load_bearing)
plus session-consistent surrogate generation.

Classification precedence (cheapest/most-reliable first):
  1. Seed list built from the corpus + policy doc at setup time (free, exact)
  2. DB cache of previously classified entities (free after first hit)
  3. LLM classification call (costs tokens, cached immediately after)
Unknowns default to internal_private on failure -- fail closed.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from governance.db import get_connection
from governance.external_adapter import LLMClient
from governance.models import Entity, EntityClass

# Very small, dependency-free entity spotter. Real deployments should swap this
# for spaCy NER (see LLD 6.1 tech stack); this regex-based version keeps the
# reference implementation runnable with zero extra downloads.
_CAPITALIZED_RUN = re.compile(r"\b([A-Z][a-zA-Z&.]*(?:\s+[A-Z][a-zA-Z&.]*){0,3})\b")
_AMOUNT = re.compile(r"\b(\d+(?:\.\d+)?\s*(?:crore|lakh|cr|%|percent))\b", re.IGNORECASE)
_STOPWORDS = {
    "The", "This", "That", "What", "Which", "Who", "When", "Where", "Why", "How",
    "A", "An", "Our", "Their", "We", "They", "I", "You",
}


class EntityRegistry:
    def __init__(self, db_path: str, llm_client: LLMClient, seed_list_path: str | None = None):
        self._db_path = db_path
        self._llm = llm_client
        self._seed: dict[str, EntityClass] = {}
        if seed_list_path and Path(seed_list_path).exists():
            self._load_seed(seed_list_path)

    def _load_seed(self, path: str) -> None:
        data = json.loads(Path(path).read_text())
        for entry in data.get("internal_private", []):
            self._seed[entry.lower()] = EntityClass.INTERNAL_PRIVATE
        for entry in data.get("public_load_bearing", []):
            self._seed[entry.lower()] = EntityClass.PUBLIC_LOAD_BEARING

    # ---------- extraction ----------

    def extract(self, text: str) -> list[Entity]:
        found: dict[str, Entity] = {}

        for match in _CAPITALIZED_RUN.finditer(text):
            surface = match.group(1).strip()
            first_word = surface.split()[0]
            if first_word in _STOPWORDS or len(surface) < 3:
                continue
            normalized = surface.lower()
            if normalized in found:
                continue
            found[normalized] = Entity(
                surface_form=surface,
                normalized_form=normalized,
                entity_type=self._guess_type(surface),
                classification=EntityClass.UNKNOWN,
            )

        for match in _AMOUNT.finditer(text):
            surface = match.group(1).strip()
            normalized = surface.lower()
            if normalized not in found:
                found[normalized] = Entity(
                    surface_form=surface,
                    normalized_form=normalized,
                    entity_type="amount",
                    # Amounts alone rarely identify anything on their own; treat
                    # as internal_private by default (conservative) unless later
                    # overridden -- they still get substituted for safety.
                    classification=EntityClass.UNKNOWN,
                )

        return list(found.values())

    @staticmethod
    def _guess_type(surface: str) -> str:
        lowered = surface.lower()
        location_hints = {"bangalore", "chennai", "mumbai", "delhi", "pune", "hyderabad"}
        if lowered in location_hints:
            return "location"
        if any(w in lowered for w in ("team", "department", "division", "channel")):
            return "org_unit"
        if any(w in lowered for w in ("inc", "ltd", "llc", "corp", "components", "industries")):
            return "company"
        return "other"

    # ---------- classification ----------

    def classify(self, entities: list[Entity]) -> list[Entity]:
        return [self._classify_one(e) for e in entities]

    def _classify_one(self, entity: Entity) -> Entity:
        seed_hit = self._seed.get(entity.normalized_form)
        if seed_hit is not None:
            entity.classification = seed_hit
            entity.source = "seed_list"
            entity.confidence = 1.0
            return entity

        cached = self._cache_get(entity.normalized_form)
        if cached is not None:
            entity.classification = cached["classification"]
            entity.confidence = cached["confidence"]
            entity.source = "internal_registry" if cached["source"] == "seed_list" else "llm"
            return entity

        try:
            result = self._llm.classify_entity(entity.surface_form, entity.entity_type)
            classification = EntityClass(result.get("classification", "internal_private"))
            confidence = float(result.get("confidence", 0.5))
        except Exception:
            # Fail closed: unclassifiable entity is treated as private so it
            # gets substituted rather than risk leaking it unmodified.
            classification = EntityClass.INTERNAL_PRIVATE
            confidence = 0.0

        entity.classification = classification
        entity.confidence = confidence
        entity.source = "llm"
        self._cache_put(entity, source="llm")
        return entity

    def _cache_get(self, normalized_form: str) -> dict | None:
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                "SELECT classification, confidence, source FROM entity_cache WHERE normalized_form = ?",
                (normalized_form,),
            ).fetchone()
        if row is None:
            return None
        return {
            "classification": EntityClass(row["classification"]),
            "confidence": row["confidence"],
            "source": row["source"],
        }

    def _cache_put(self, entity: Entity, source: str) -> None:
        with get_connection(self._db_path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO entity_cache
                   (normalized_form, surface_form, entity_type, classification,
                    confidence, source, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    entity.normalized_form,
                    entity.surface_form,
                    entity.entity_type,
                    entity.classification.value,
                    entity.confidence,
                    source,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    # ---------- surrogate generation ----------

    _SURROGATE_COMPANIES = [
        "Meridian Parts", "Anchorline Components", "Verdant Supply Co",
        "Brightfield Industries", "Northgate Manufacturing",
    ]
    _SURROGATE_LOCATIONS = ["Chennai", "Pune", "Kochi", "Nagpur", "Indore"]
    _SURROGATE_PEOPLE = ["Priya Menon", "Arjun Rao", "Kavita Shah", "Rohan Iyer"]

    def surrogate_for(self, entity: Entity, session_id: str) -> str:
        existing = self._session_lookup(session_id, entity.normalized_form)
        if existing:
            return existing

        surrogate = self._generate_surrogate(entity, session_id)
        self._session_store(session_id, entity, surrogate)
        return surrogate

    def _generate_surrogate(self, entity: Entity, session_id: str) -> str:
        pool = {
            "company": self._SURROGATE_COMPANIES,
            "location": self._SURROGATE_LOCATIONS,
            "person": self._SURROGATE_PEOPLE,
            "org_unit": self._SURROGATE_LOCATIONS,  # e.g. "Chennai team"
        }.get(entity.entity_type, self._SURROGATE_COMPANIES)

        with get_connection(self._db_path) as conn:
            used = {
                r["surrogate_text"]
                for r in conn.execute(
                    "SELECT surrogate_text FROM session_substitutes WHERE session_id = ?",
                    (session_id,),
                ).fetchall()
            }
        for candidate in pool:
            if candidate not in used:
                if entity.entity_type == "org_unit":
                    return f"{candidate} team"
                return candidate
        # Pool exhausted -- deterministic fallback keeps type-consistency.
        return f"{entity.entity_type.title()}-{abs(hash(entity.normalized_form)) % 1000}"

    def _session_lookup(self, session_id: str, real_entity: str) -> str | None:
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                "SELECT surrogate_text FROM session_substitutes WHERE session_id=? AND real_entity=?",
                (session_id, real_entity),
            ).fetchone()
        return row["surrogate_text"] if row else None

    def _session_store(self, session_id: str, entity: Entity, surrogate: str) -> None:
        with get_connection(self._db_path) as conn:
            conn.execute(
                """INSERT OR REPLACE INTO session_substitutes
                   (session_id, real_entity, surrogate_text, entity_type, created_at)
                   VALUES (?,?,?,?,?)""",
                (
                    session_id,
                    entity.normalized_form,
                    surrogate,
                    entity.entity_type,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def reverse_map(self, session_id: str) -> dict[str, str]:
        """surrogate_text -> original surface form, for response reconstruction."""
        with get_connection(self._db_path) as conn:
            rows = conn.execute(
                "SELECT real_entity, surrogate_text FROM session_substitutes WHERE session_id=?",
                (session_id,),
            ).fetchall()
        return {r["surrogate_text"]: r["real_entity"] for r in rows}
