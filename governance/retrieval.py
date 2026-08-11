"""Minimal keyword-based retrieval over the local corpus, scoped to what an
identity is entitled to reach.

NOTE: the hackathon kit supplies a working retrieval layer over the real
Kestrel corpus -- this module is a stand-in so the governance layer is
runnable and testable end-to-end before that kit lands. Swap this out for the
supplied retrieval client without touching any other module; it is consumed
only through `search()`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from governance.entitlement import EntitlementEngine
from governance.models import Identity

_WORD_RE = re.compile(r"[a-zA-Z]+")


class CorpusRetriever:
    def __init__(self, corpus_dir: str, entitlement_engine: EntitlementEngine):
        self._items: list[dict] = []
        self._entitlement = entitlement_engine
        corpus_path = Path(corpus_dir)
        if corpus_path.exists():
            for f in sorted(corpus_path.glob("*.json")):
                self._items.append(json.loads(f.read_text()))

    def search(self, identity: Identity, query: str, top_k: int = 3) -> list[dict]:
        """Returns entitled corpus items ranked by naive keyword overlap.
        Never returns an item the identity is not entitled to -- entitlement
        is enforced HERE, pre-retrieval, not filtered afterwards."""
        query_words = {w.lower() for w in _WORD_RE.findall(query)}
        scored = []
        for item in self._items:
            if not self._entitlement.is_entitled(identity, item["id"]):
                continue
            content_words = {w.lower() for w in _WORD_RE.findall(item.get("content", ""))}
            overlap = len(query_words & content_words)
            if overlap > 0:
                scored.append((overlap, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:top_k]]

    def requester_lacks_entitlement(self, identity: Identity, query: str) -> bool:
        """True if the query appears to target material the identity cannot
        reach at all (used to distinguish REFUSE from 'answerable internally
        some other way'). Heuristic: any keyword-matching item exists in the
        full corpus but none are entitled."""
        query_words = {w.lower() for w in _WORD_RE.findall(query)}
        any_match_at_all = False
        for item in self._items:
            content_words = {w.lower() for w in _WORD_RE.findall(item.get("content", ""))}
            if query_words & content_words:
                any_match_at_all = True
                if self._entitlement.is_entitled(identity, item["id"]):
                    return False
        return any_match_at_all
