"""Markdown offline determinista, redacción IA con fallback y rechazo 422 de PDF/imagen sin API key."""

from __future__ import annotations

import pytest

from app.errors import AIExtractionError
from app.services import ai_service
from tests.conftest import SAMPLES, post_file

CLEAN = (SAMPLES / "valid_batch.csv").read_bytes()
DIRTY = (SAMPLES / "dirty_batch.csv").read_bytes()


def test_offline_markdown_without_api_key(client):
    body = post_file(client, "dirty_batch.csv", DIRTY, "text/csv").json()
    assert body["ai_used_for_narrative"] is False
    md = body["markdown_report"]
    for expected in ("RECHAZADO", "ERR_NULL", "ERR_DUP", "WARN_OUTLIER_IQR", *body["hashes"].values()):
        assert expected in md
    assert "narrative_fallback_reason" not in body["extra"]


def test_offline_report_is_fully_reproducible(client):
    a = post_file(client, "dirty_batch.csv", DIRTY, "text/csv").json()
    b = post_file(client, "dirty_batch.csv", DIRTY, "text/csv").json()
    assert a == b


def test_clean_batch_passes(client):
    body = post_file(client, "valid_batch.csv", CLEAN, "text/csv").json()
    assert body["extra"]["status"] == "PASS" and body["findings"] == []
    assert body["summary"] == {"total_rows": 12, "error_count": 0, "warning_count": 0, "valid_stats_rows": 12}
    assert "Sin hallazgos" in body["markdown_report"]


@pytest.mark.parametrize(
    "name,mime",
    [("factura.pdf", "application/pdf"), ("foto.png", "image/png"), ("foto.jpg", "image/jpeg"), ("scan.webp", "image/webp")],
)
def test_pdf_and_images_are_rejected_without_api_key(client, name, mime):
    resp = post_file(client, name, b"%PDF-1.4 contenido-falso", mime)
    assert resp.status_code in (400, 422)
    assert resp.json()["error"]["code"] == "GEMINI_API_KEY_MISSING"


def test_csv_and_json_never_need_the_api_key(client):
    assert post_file(client, "a.csv", CLEAN, "text/csv").status_code == 200
    assert post_file(client, "a.json", (SAMPLES / "sample_batch.json").read_bytes(), "application/json").status_code == 200


def test_ai_narrative_is_used_when_key_exists_and_hashes_are_appended(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    seen = {}

    def fake_narrative(report, settings):
        seen["report"] = report
        return "## Resumen ejecutivo\nRedacción de prueba."

    monkeypatch.setattr(ai_service, "write_narrative", fake_narrative)
    body = post_file(client, "dirty_batch.csv", DIRTY, "text/csv").json()
    assert body["ai_used_for_narrative"] is True
    assert "Redacción de prueba." in body["markdown_report"]
    assert body["hashes"]["raw_file_sha256"] in body["markdown_report"]  # evidencia determinista anexada
    assert "markdown_report" not in seen["report"]  # la IA solo lee el JSON técnico


def test_ai_failure_falls_back_to_deterministic_markdown(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")

    def boom(report, settings):
        raise AIExtractionError("cuota agotada")

    monkeypatch.setattr(ai_service, "write_narrative", boom)
    body = post_file(client, "dirty_batch.csv", DIRTY, "text/csv").json()
    assert body["ai_used_for_narrative"] is False
    assert "RECHAZADO" in body["markdown_report"]
    assert "cuota agotada" in body["extra"]["narrative_fallback_reason"]


def test_offline_flag_skips_ai_even_with_key(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    monkeypatch.setattr(ai_service, "write_narrative", lambda *a, **k: pytest.fail("no debe llamarse"))
    body = post_file(client, "valid_batch.csv", CLEAN, "text/csv", offline="true").json()
    assert body["ai_used_for_narrative"] is False


def test_pdf_with_key_is_extracted_as_ai_source(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    records = [{"ID": "T1", "Fecha": "2024-01-01", "Cliente": "Ana", "Categoria": "x", "Monto": "10"}] * 1
    monkeypatch.setattr(ai_service, "extract_records", lambda raw, mime, cols, settings: records)
    monkeypatch.setattr(ai_service, "write_narrative", lambda *a, **k: "## Resumen ejecutivo\nok")
    body = post_file(client, "scan.pdf", b"%PDF-fake", "application/pdf").json()
    assert body["source_type"] == "ai_extracted"
    assert body["summary"]["total_rows"] == 1


def test_parse_records_json_tolerates_code_fences():
    parsed = ai_service.parse_records_json('```json\n[{"id": "1"}]\n```')
    assert parsed == [{"id": "1"}]
    assert ai_service.parse_records_json('{"records": [{"id": "2"}]}') == [{"id": "2"}]
    with pytest.raises(AIExtractionError):
        ai_service.parse_records_json("no es json")
