"""Centralised, environment-driven configuration.

Nothing in this file should be hardcoded secrets. Real values come from `.env`
(gitignored); `.env.example` documents every variable a fresh checkout needs.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- External model proxy (issued at hackathon registration) ---
    proxy_base_url: str = "https://proxy.hackathon.example/v1"
    proxy_token: str = ""
    proxy_model: str = "frontier-default"
    proxy_timeout_s: int = 30

    # If true, use the deterministic local mock LLM client instead of calling the
    # real proxy. Useful for offline development and for CI. Set false for the
    # actual hackathon run once PROXY_TOKEN is issued.
    use_mock_llm: bool = True

    # --- Storage ---
    db_path: str = str(BASE_DIR / "data" / "governance.db")

    # --- Supplied kit data (paths are overridable once the real kit lands) ---
    entitlement_matrix_path: str = str(BASE_DIR / "data" / "entitlement_matrix.json")
    corpus_dir: str = str(BASE_DIR / "data" / "kestrel_corpus")
    seed_entities_path: str = str(BASE_DIR / "data" / "seed_entities.json")

    # --- Governance behaviour ---
    default_strictness: float = 0.5
    accumulation_window: int = 50
    accumulation_theme_threshold: int = 3

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
