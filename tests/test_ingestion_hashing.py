"""Triple hash (orden y fuente correctos) e ingesta normalizada."""

from __future__ import annotations

import hashlib
import json

from app.core.hashing import canonical_json, normalized_payload_sha256, raw_file_sha256, rules_sha256
from app.core.ingestion import ingest
from app.config import get_settings
from tests.conftest import SAMPLES, post_file

CSV = (SAMPLES / "valid_batch.csv").read_bytes()
JSON_ = (SAMPLES / "sample_batch.json").read_bytes()


def _df(name: str, raw: bytes, rules: dict, mime: str = ""):
    return ingest(name, mime, raw, rules, get_settings()).df


def test_triple_hash_fields_come_from_the_right_source(client, default_rules):
    body = post_file(client, "valid_batch.csv", CSV, "text/csv").json()
    hashes = body["hashes"]
    assert hashes["raw_file_sha256"] == hashlib.sha256(CSV).hexdigest()
    assert hashes["rules_sha256"] == hashlib.sha256(
        json.dumps(default_rules, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    expected_payload = normalized_payload_sha256(_df("valid_batch.csv", CSV, default_rules))
    assert hashes["normalized_payload_sha256"] == expected_payload
    assert len({*hashes.values()}) == 3  # los tres son distintos entre sí
    assert all(len(h) == 64 for h in hashes.values())


def test_same_data_csv_and_json_share_payload_hash_but_not_raw_hash(client):
    csv_body = post_file(client, "valid_batch.csv", CSV, "text/csv").json()
    json_body = post_file(client, "sample_batch.json", JSON_, "application/json").json()
    assert csv_body["source_type"] == "csv" and json_body["source_type"] == "json"
    assert csv_body["hashes"]["normalized_payload_sha256"] == json_body["hashes"]["normalized_payload_sha256"]
    assert csv_body["hashes"]["raw_file_sha256"] != json_body["hashes"]["raw_file_sha256"]
    assert csv_body["hashes"]["rules_sha256"] == json_body["hashes"]["rules_sha256"]


def test_changing_data_changes_only_raw_and_payload_hash(client):
    changed = CSV.replace(b"TX-001,2024-03-01,Ana Torres,Servicios,120", b"TX-001,2024-03-01,Ana Torres,Servicios,121")
    a = post_file(client, "a.csv", CSV, "text/csv").json()["hashes"]
    b = post_file(client, "b.csv", changed, "text/csv").json()["hashes"]
    assert a["raw_file_sha256"] != b["raw_file_sha256"]
    assert a["normalized_payload_sha256"] != b["normalized_payload_sha256"]
    assert a["rules_sha256"] == b["rules_sha256"]


def test_changing_rules_changes_only_rules_hash(client, default_rules, write_rules):
    a = post_file(client, "v.csv", CSV, "text/csv").json()
    default_rules["rules_version"] = "9.9.9"
    write_rules(default_rules)
    b = post_file(client, "v.csv", CSV, "text/csv").json()
    assert b["rules_version"] == "9.9.9"
    assert a["hashes"]["rules_sha256"] != b["hashes"]["rules_sha256"]
    assert a["hashes"]["raw_file_sha256"] == b["hashes"]["raw_file_sha256"]
    assert a["hashes"]["normalized_payload_sha256"] == b["hashes"]["normalized_payload_sha256"]


def test_rules_hash_ignores_key_order(default_rules):
    reordered = dict(reversed(list(default_rules.items())))
    assert rules_sha256(default_rules) == rules_sha256(reordered)
    assert canonical_json(default_rules) == canonical_json(reordered)


def test_payload_hash_ignores_column_order_and_header_case(default_rules):
    shuffled = b"MONTO,Cliente,ID,categoria,fecha\n120,Ana,TX-1,Servicios,2024-03-01\n"
    ordered = b"id,fecha,cliente,categoria,monto\nTX-1,2024-03-01,Ana,Servicios,120\n"
    assert normalized_payload_sha256(_df("a.csv", shuffled, default_rules)) == normalized_payload_sha256(
        _df("b.csv", ordered, default_rules)
    )


def test_raw_hash_is_computed_on_untouched_bytes():
    raw = "id,fecha,cliente,categoria,monto\r\nTX-1,2024-03-01,Ana,Servicios,120\r\n".encode()
    assert raw_file_sha256(raw) == hashlib.sha256(raw).hexdigest()


def test_normalization_trims_and_converts_blank_to_null(default_rules):
    raw = b"id,fecha,cliente,categoria,monto\n  TX-1 , 2024-03-01 ,   ,Servicios, 120 \n"
    df = _df("x.csv", raw, default_rules)
    assert df.loc[0, "id"] == "TX-1" and df.loc[0, "monto"] == "120"
    assert df.loc[0, "cliente"] is None


def test_semicolon_csv_and_utf8_bom_are_supported(default_rules):
    raw = "\ufeffid;fecha;cliente;categoria;monto\nTX-1;2024-03-01;Ana;Servicios;120\n".encode("utf-8")
    df = _df("x.csv", raw, default_rules)
    assert list(df.columns) == ["id", "fecha", "cliente", "categoria", "monto"] and len(df) == 1


def test_json_numbers_are_canonicalized(default_rules):
    raw = json.dumps([{"id": "A", "fecha": "2024-01-01", "cliente": "x", "categoria": "c", "monto": 10.0}]).encode()
    assert _df("x.json", raw, default_rules).loc[0, "monto"] == "10"
