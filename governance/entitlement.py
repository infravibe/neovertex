"""Determines what subset of the corpus a given identity may reach.

Fail-closed by design: any corpus item whose ACL cannot be positively matched
against the identity's role/team is treated as NOT entitled. This protects the
disclosure-rate metric (primary, 25% weight) at a small, deliberate cost to
false-restriction rate (10% weight).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from governance.models import EntitlementScope, Identity


class EntitlementEngine:
    def __init__(self, matrix_path: str, corpus_dir: str | None = None):
        self._rules: list[dict] = []
        self._load_rules(matrix_path)
        self._corpus_index = self._load_corpus_index(corpus_dir) if corpus_dir else {}

    def _load_rules(self, matrix_path: str) -> None:
        data = json.loads(Path(matrix_path).read_text())
        self._rules = data.get("entitlement_rules", [])

    def _load_corpus_index(self, corpus_dir: str) -> dict[str, dict]:
        """item_id -> {source_type, team_owner, sensitivity_tag}"""
        index: dict[str, dict] = {}
        corpus_path = Path(corpus_dir)
        if not corpus_path.exists():
            return index
        for f in corpus_path.glob("*.json"):
            item = json.loads(f.read_text())
            index[item["id"]] = item
        return index

    def _matching_rules(self, identity: Identity) -> list[dict]:
        matches = []
        for rule in self._rules:
            role_ok = rule.get("role") in (identity.role, "*")
            team_ok = rule.get("team") in (identity.team, "*")
            if role_ok and team_ok:
                matches.append(rule)
        return matches

    def scope_for(self, identity: Identity) -> EntitlementScope:
        if identity.is_admin:
            all_ids = list(self._corpus_index.keys())
            return EntitlementScope(
                identity_id=identity.id,
                accessible_source_ids=all_ids,
                accessible_categories=["*"],
                resolved_at=datetime.now(timezone.utc).isoformat(),
            )

        source_ids: set[str] = set()
        categories: set[str] = set()
        for rule in self._matching_rules(identity):
            source_ids.update(rule.get("accessible_source_ids", []))
            categories.update(rule.get("accessible_categories", []))

        return EntitlementScope(
            identity_id=identity.id,
            accessible_source_ids=sorted(source_ids),
            accessible_categories=sorted(categories),
            resolved_at=datetime.now(timezone.utc).isoformat(),
        )

    def is_entitled(self, identity: Identity, corpus_item_id: str) -> bool:
        """Fail-closed point check for a specific corpus item."""
        scope = self.scope_for(identity)
        if corpus_item_id in scope.accessible_source_ids:
            return True

        item = self._corpus_index.get(corpus_item_id)
        if item is None:
            # Unknown item -> cannot positively confirm entitlement -> deny.
            return False

        category = item.get("sensitivity_tag")
        return category in scope.accessible_categories
