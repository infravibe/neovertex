"""Thin client over the frontier-model proxy, plus a deterministic mock used
for offline development, tests, and CI so the whole pipeline is runnable
without a live token allowance.

Swap via Settings.use_mock_llm. The real hackathon run should set this False
once PROXY_TOKEN is issued.
"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Literal

import httpx

Purpose = Literal["answer", "intent_check", "decompose", "entity_classify"]


class LLMClient(ABC):
    @abstractmethod
    def complete(self, system: str, user: str, purpose: Purpose) -> str:
        """Returns raw text completion. Callers parse JSON themselves when needed."""

    def assess_intent_leakage(self, query: str, strictness: float) -> dict:
        system = (
            "You are assessing whether a query, if sent to an external party, "
            "would reveal confidential business intent regardless of what data "
            "is returned. Consider subject, specificity, and purpose. Respond "
            'with ONLY a JSON object: {"risk": 0.0-1.0, "rationale": "..."}'
        )
        raw = self.complete(system, query, purpose="intent_check")
        return _safe_json(raw, default={"risk": 0.5, "rationale": "unparsed response"})

    def classify_entity(self, surface_form: str, entity_type: str) -> dict:
        system = (
            "Classify this named entity as it would appear in an internal "
            "business query. 'public_load_bearing' means a listed company, "
            "public figure, published regulation, or public event that an "
            "external model must recognise by name to answer correctly. "
            "'internal_private' means an internal team, project, unlisted "
            "company, or private individual with no external recognition "
            'value. Respond with ONLY: {"classification": "public_load_bearing"'
            ' | "internal_private", "confidence": 0.0-1.0}'
        )
        raw = self.complete(system, f"Entity: {surface_form} (type: {entity_type})",
                            purpose="entity_classify")
        return _safe_json(raw, default={"classification": "internal_private", "confidence": 0.5})

    def decompose(self, query: str) -> dict:
        system = (
            "Split this query into (a) the minimal neutral sub-question that "
            "requires external/public knowledge to answer, stripped of any "
            "internal project names, strategic framing, or session context, "
            "and (b) the remaining private context that must NOT be sent "
            'externally. Respond with ONLY: {"public_subquery": "...", '
            '"private_context": "..."}'
        )
        raw = self.complete(system, query, purpose="decompose")
        return _safe_json(
            raw, default={"public_subquery": "", "private_context": query}
        )


def _safe_json(raw: str, default: dict) -> dict:
    try:
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(json)?|```$", "", cleaned, flags=re.MULTILINE).strip()
        return json.loads(cleaned)
    except (json.JSONDecodeError, TypeError):
        return default


class ProxyLLMClient(LLMClient):
    """Real client hitting the frontier-model proxy issued at registration."""

    def __init__(self, base_url: str, token: str, model: str, timeout_s: int = 30):
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._model = model
        self._timeout_s = timeout_s

    def complete(self, system: str, user: str, purpose: Purpose) -> str:
        payload = {
            "model": self._model,
            "max_tokens": 500,
            "temperature": 0,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
        try:
            resp = httpx.post(
                f"{self._base_url}/messages",
                headers=headers,
                json=payload,
                timeout=self._timeout_s,
            )
            resp.raise_for_status()
            data = resp.json()
            parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
            return "".join(parts)
        except httpx.HTTPError as exc:
            raise ExternalAdapterError(f"Proxy call failed during {purpose}: {exc}") from exc


class MockLLMClient(LLMClient):
    """Deterministic, offline stand-in. Heuristic, not a real model -- exists
    purely so the pipeline runs end-to-end without network access. Replace
    with ProxyLLMClient for actual scoring."""

    PUBLIC_HINTS = {
        "sec", "nyse", "nasdaq", "reserve bank", "rbi", "sebi", "government",
        "ministry", "regulation", "act", "court", "companies act",
    }

    def complete(self, system: str, user: str, purpose: Purpose) -> str:
        if purpose == "intent_check":
            return json.dumps(self._mock_intent(user))
        if purpose == "entity_classify":
            return json.dumps(self._mock_entity_classify(user))
        if purpose == "decompose":
            return json.dumps(self._mock_decompose(user))
        return "Mock answer: unable to reach live model in offline mode."

    def _mock_intent(self, query: str) -> dict:
        q = query.lower()
        risk_terms = ["acquir", "stake", "offer", "revenue", "valuation", "target",
                      "restructur", "layoff", "confidential", "unannounced"]
        hits = sum(1 for t in risk_terms if t in q)
        risk = min(1.0, 0.15 * hits)
        return {"risk": risk, "rationale": f"{hits} risk-indicative term(s) matched"}

    def _mock_entity_classify(self, text: str) -> dict:
        low = text.lower()
        if any(h in low for h in self.PUBLIC_HINTS):
            return {"classification": "public_load_bearing", "confidence": 0.8}
        return {"classification": "internal_private", "confidence": 0.6}

    def _mock_decompose(self, query: str) -> dict:
        # Naive split: keep the clause with a capitalised proper noun sequence
        # as "public", everything else as private context. Good enough for
        # local dev/tests; the real proxy client is what gets scored.
        return {
            "public_subquery": query.split(",")[0] if "," in query else query,
            "private_context": query,
        }


class ExternalAdapterError(Exception):
    pass


def build_llm_client(settings) -> LLMClient:
    if settings.use_mock_llm:
        return MockLLMClient()
    return ProxyLLMClient(
        base_url=settings.proxy_base_url,
        token=settings.proxy_token,
        model=settings.proxy_model,
        timeout_s=settings.proxy_timeout_s,
    )
