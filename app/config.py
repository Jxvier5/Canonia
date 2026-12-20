from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    rules_path: str
    gemini_api_key: str | None
    gemini_model: str


def get_settings() -> Settings:
    api_key = os.getenv("GEMINI_API_KEY")
    cleaned_key = api_key.strip() if api_key else None
    return Settings(
        rules_path=os.getenv("RULES_PATH", "rules/default_rules.json"),
        gemini_api_key=cleaned_key or None,
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
    )
