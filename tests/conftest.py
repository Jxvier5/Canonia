"""Fixtures compartidas. Las pruebas son 100% offline: nunca usan una API key real."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "sample_data"
DEFAULT_RULES_PATH = ROOT / "rules" / "default_rules.json"


@pytest.fixture(autouse=True)
def _offline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Garantiza modo offline y reglas por defecto en cada prueba."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("RULES_PATH", str(DEFAULT_RULES_PATH))


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def default_rules() -> dict:
    """Copia editable del ruleset por defecto."""
    return copy.deepcopy(json.loads(DEFAULT_RULES_PATH.read_text(encoding="utf-8")))


@pytest.fixture
def write_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Escribe un ruleset en un temporal y apunta RULES_PATH hacia él."""

    def _write(rules: dict | str) -> Path:
        path = tmp_path / "rules.json"
        path.write_text(rules if isinstance(rules, str) else json.dumps(rules), encoding="utf-8")
        monkeypatch.setenv("RULES_PATH", str(path))
        return path

    return _write


def post_file(client: TestClient, name: str, content: bytes, mime: str, **data):
    return client.post("/audit/batch", files={"file": (name, content, mime)}, data=data)
