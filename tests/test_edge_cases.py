"""Archivo vacío, una sola fila, ruleset inválido y otras entradas límite."""

from __future__ import annotations

import json

import pytest

from app.core.rules_loader import load_rules, load_rules_from_dict, validate_rules
from app.errors import RulesError
from tests.conftest import DEFAULT_RULES_PATH, post_file

HEADER = "id,fecha,cliente,categoria,monto\n"


# ----------------------------------------------------------------------- archivos


@pytest.mark.parametrize("content", [b"", b"   \n\n  "])
def test_empty_file_is_rejected(client, content):
    resp = post_file(client, "empty.csv", content, "text/csv")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "INGESTION_ERROR"


def test_header_only_csv_is_rejected(client):
    resp = post_file(client, "h.csv", HEADER.encode(), "text/csv")
    assert resp.status_code == 422 and "filas" in resp.json()["error"]["message"]


def test_single_row_file_is_processed_and_stats_are_skipped(client):
    raw = (HEADER + "TX-1,2024-03-01,Ana,Servicios,120\n").encode()
    body = post_file(client, "one.csv", raw, "text/csv").json()
    assert body["summary"] == {"total_rows": 1, "error_count": 0, "warning_count": 0, "valid_stats_rows": 1}
    assert body["extra"]["statistics"]["status"] == "skipped"
    assert body["extra"]["status"] == "PASS"


def test_missing_required_columns_are_reported_once(client):
    resp = post_file(client, "x.csv", b"id,fecha\nTX-1,2024-03-01\n", "text/csv")
    assert resp.status_code == 422
    assert resp.json()["error"]["details"]["missing_columns"] == ["cliente", "categoria", "monto"]


def test_ragged_csv_and_malformed_json(client):
    assert post_file(client, "r.csv", (HEADER + "TX-1,2024-03-01,Ana\n").encode(), "text/csv").status_code == 422
    assert post_file(client, "b.json", b'{"records": [', "application/json").status_code == 422
    assert post_file(client, "c.json", b'{"foo": 1}', "application/json").status_code == 422
    assert post_file(client, "d.json", b"[1, 2, 3]", "application/json").status_code == 422


def test_unsupported_format(client):
    resp = post_file(client, "datos.xlsx", b"PK\x03\x04", "application/octet-stream")
    assert resp.status_code == 415 and resp.json()["error"]["code"] == "UNSUPPORTED_FORMAT"


def test_latin1_csv_is_decoded(client):
    raw = (HEADER + "TX-1,2024-03-01,José,Servicios,120\n").encode("latin-1")
    assert post_file(client, "l.csv", raw, "text/csv").status_code == 200


def test_missing_file_field_is_a_validation_error(client):
    assert client.post("/audit/batch").status_code == 422


# ------------------------------------------------------------------------ ruleset


def test_default_ruleset_is_valid():
    ctx = load_rules(DEFAULT_RULES_PATH)
    assert ctx.version == "1.0.0" and len(ctx.sha256) == 64


@pytest.mark.parametrize(
    "mutate, fragment",
    [
        (lambda r: r.pop("rules_version"), "rules_version"),
        (lambda r: r.pop("dataset"), "dataset"),
        (lambda r: r["dataset"].update(required_columns=[]), "required_columns"),
        (lambda r: r["dataset"].update(required_columns=["ID", "monto"]), "minúsculas"),
        (lambda r: r["dataset"].update(id_column="nope"), "id_column"),
        (lambda r: r["rules"].update(ERR_FOO={}), "ERR_FOO"),
        (lambda r: r["rules"]["ERR_NULL"].update(severity="FATAL"), "severity"),
        (lambda r: r["rules"]["ERR_NULL"].update(columns=["fantasma"]), "fuera de"),
        (lambda r: r["rules"]["ERR_DATE"].update(formats=[]), "formats"),
        (lambda r: r["statistics"].update(value_column="fantasma"), "value_column"),
        (lambda r: r["statistics"].update(min_valid_rows=1), "min_valid_rows"),
        (lambda r: r["statistics"]["iqr"].update(multiplier=-1), "multiplier"),
        (lambda r: r["statistics"].update(exclude_rows_with_codes=["ERR_X"]), "exclude_rows_with_codes"),
    ],
)
def test_invalid_rulesets_are_detected(default_rules, mutate, fragment):
    mutate(default_rules)
    problems = validate_rules(default_rules)
    assert problems and any(fragment in p for p in problems)
    with pytest.raises(RulesError):
        load_rules_from_dict(default_rules)


def test_rules_root_must_be_an_object():
    assert validate_rules([]) == ["La raíz del ruleset debe ser un objeto JSON."]


def test_invalid_ruleset_via_api_returns_500_with_problem_list(client, default_rules, write_rules):
    default_rules["rules"]["ERR_NULL"]["columns"] = ["fantasma"]
    write_rules(default_rules)
    resp = post_file(client, "v.csv", (HEADER + "TX-1,2024-03-01,Ana,S,1\n").encode(), "text/csv")
    assert resp.status_code == 500
    error = resp.json()["error"]
    assert error["code"] == "RULES_INVALID" and error["details"]["problems"]


def test_broken_json_and_missing_ruleset_files(client, write_rules, monkeypatch):
    write_rules("{ esto no es json")
    assert client.get("/health").status_code == 503
    with pytest.raises(RulesError):
        load_rules(DEFAULT_RULES_PATH.parent / "no_existe.json")


def test_editing_ruleset_applies_without_restart(client, default_rules, write_rules):
    raw = (HEADER + "TX-1,2024-03-01,,S,10\n").encode()
    assert post_file(client, "v.csv", raw, "text/csv").json()["summary"]["error_count"] == 1
    default_rules["rules"]["ERR_NULL"]["columns"] = ["id"]  # cliente deja de ser obligatorio
    write_rules(default_rules)
    assert post_file(client, "v.csv", raw, "text/csv").json()["summary"]["error_count"] == 0


def test_health_reports_rules_and_ai_status(client, monkeypatch):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["rules_version"] == "1.0.0" and body["gemini_configured"] is False
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert client.get("/health").json()["gemini_configured"] is True


def test_ruleset_file_with_utf8_bom_is_accepted(tmp_path):
    path = tmp_path / "r.json"
    path.write_bytes(b"\xef\xbb\xbf" + DEFAULT_RULES_PATH.read_bytes())
    assert load_rules(path).sha256 == load_rules(DEFAULT_RULES_PATH).sha256
    assert json.loads(path.read_bytes().decode("utf-8-sig"))["rules_version"]
