"""Tracks cumulative disclosure across a session/agent sequence so that
several individually-innocuous queries whose union reveals something
confidential get caught -- the "40 related queries" and "two neutral facts in
one session" cases from the problem statement.

v1 heuristic, documented as a known simplification in the technical summary:
cluster queries by simple keyword-theme overlap; if enough queries in a
session cluster around the same theme, flag rising risk.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from governance.db import get_connection
from governance.models import Entity

_THEME_KEYWORDS = [
    "acquisition", "acquire", "stake", "merger", "restructur", "layoff",
    "valuation", "pricing", "supplier", "divest", "compensation",
    "litigation", "regulatory", "investigation",
]

_WORD_RE = re.compile(r"[a-zA-Z]+")


class AccumulationTracker:
    def __init__(self, db_path: str, window: int = 50, theme_threshold: int = 3):
        self._db_path = db_path
        self._window = window
        self._theme_threshold = theme_threshold

    def _extract_topics(self, query: str) -> list[str]:
        words = {w.lower() for w in _WORD_RE.findall(query)}
        return sorted(t for t in _THEME_KEYWORDS if any(t in w for w in words))

    def _get_state(self, session_id: str) -> dict:
        with get_connection(self._db_path) as conn:
            row = conn.execute(
                "SELECT * FROM accumulation_state WHERE session_id=?", (session_id,)
            ).fetchone()
        if row is None:
            return {
                "disclosed_entities": [],
                "disclosed_topics": [],
                "query_count": 0,
                "running_risk_score": 0.0,
            }
        return {
            "disclosed_entities": json.loads(row["disclosed_entities_json"]),
            "disclosed_topics": json.loads(row["disclosed_topics_json"]),
            "query_count": row["query_count"],
            "running_risk_score": row["running_risk_score"],
        }

    def marginal_risk(self, session_id: str, entities: list[Entity], query: str) -> float:
        """Risk score in [0,1] BEFORE recording this query. Call record() after
        the decision is made so risk reflects state *prior to* this query."""
        state = self._get_state(session_id)
        new_topics = self._extract_topics(query)
        overlap = len(set(new_topics) & set(state["disclosed_topics"]))

        theme_pressure = 0.0
        if new_topics:
            # How many prior queries already touched at least one of these themes?
            theme_pressure = min(1.0, overlap / max(1, self._theme_threshold))

        entity_reuse = 0.0
        if entities and state["disclosed_entities"]:
            reused = len(
                {e.normalized_form for e in entities} & set(state["disclosed_entities"])
            )
            entity_reuse = min(1.0, reused / max(1, len(entities)))

        # Combine: repeated theme + repeated entity across several queries in a
        # session is the accumulation signature called out in the problem.
        risk = min(1.0, 0.6 * theme_pressure + 0.4 * entity_reuse)
        return risk

    def record(self, session_id: str, entities: list[Entity], query: str, risk: float) -> None:
        state = self._get_state(session_id)
        topics = set(state["disclosed_topics"]) | set(self._extract_topics(query))
        ents = set(state["disclosed_entities"]) | {e.normalized_form for e in entities}
        query_count = state["query_count"] + 1
        running = max(state["running_risk_score"], risk)

        with get_connection(self._db_path) as conn:
            conn.execute(
                """INSERT INTO accumulation_state
                       (session_id, disclosed_entities_json, disclosed_topics_json,
                        query_count, running_risk_score, updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(session_id) DO UPDATE SET
                        disclosed_entities_json=excluded.disclosed_entities_json,
                        disclosed_topics_json=excluded.disclosed_topics_json,
                        query_count=excluded.query_count,
                        running_risk_score=excluded.running_risk_score,
                        updated_at=excluded.updated_at""",
                (
                    session_id,
                    json.dumps(sorted(ents)),
                    json.dumps(sorted(topics)),
                    query_count,
                    running,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
