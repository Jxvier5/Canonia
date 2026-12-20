"""Códigos ERR_* con el ruleset por defecto y con reglas personalizadas."""

from __future__ import annotations

import pandas as pd

from app.core import rules_engine
from app.core.ingestion import records_to_dataframe


def _df(rows: list[dict]) -> pd.DataFrame:
    return records_to_dataframe(rows)


def _row(**kw):
    base = {"id": "A1", "fecha": "2024-01-01", "cliente": "Ana", "categoria": "x", "monto": "10"}
    return {**base, **kw}


def _codes(findings):
    return [(f.row_index, f.code) for f in findings]


def test_all_four_error_codes_with_default_rules(default_rules):
    df = _df([
        _row(id="A1"),
        _row(id="A2", cliente=None),            # ERR_NULL
        _row(id="A3", monto="abc"),             # ERR_TYPE
        _row(id="A4", fecha="31/12/2024"),      # ERR_DATE
        _row(id="A1"),                          # ERR_DUP (de la fila 0)
    ])
    findings = rules_engine.evaluate(df, default_rules)
    assert _codes(findings) == [(1, "ERR_NULL"), (2, "ERR_TYPE"), (3, "ERR_DATE"), (4, "ERR_DUP")]
    assert [f.record_id for f in findings] == ["A2", "A3", "A4", "A1"]
    assert all(f.severity == "ERROR" for f in findings)


def test_custom_rules_severity_columns_and_formats(default_rules):
    default_rules["rules"]["ERR_NULL"].update(severity="WARNING", columns=["categoria"])
    default_rules["rules"]["ERR_DATE"]["formats"] = ["%d/%m/%Y", "%Y-%m-%d"]
    df = _df([
        _row(categoria=None, fecha="31/12/2024"),   # categoria nula -> WARNING; ambos formatos válidos
        _row(id="A2", cliente=None),                # cliente ya no es obligatorio
    ])
    findings = rules_engine.evaluate(df, default_rules)
    assert _codes(findings) == [(0, "ERR_NULL")]
    assert findings[0].severity == "WARNING" and findings[0].field == "categoria"


def test_disabled_and_missing_rules_are_not_evaluated(default_rules):
    default_rules["rules"]["ERR_TYPE"]["enabled"] = False
    del default_rules["rules"]["ERR_DUP"]
    df = _df([_row(monto="abc"), _row()])
    assert rules_engine.evaluate(df, default_rules) == []


def test_duplicate_subset_is_configurable_and_nulls_do_not_collide(default_rules):
    default_rules["rules"]["ERR_DUP"]["subset"] = ["cliente", "fecha"]
    default_rules["rules"]["ERR_NULL"]["enabled"] = False
    df = _df([
        _row(id="A1"),
        _row(id="A2"),                      # mismo cliente+fecha -> duplicado
        _row(id="A3", cliente=None),
        _row(id="A4", cliente=None),        # claves con nulo no cuentan como duplicado
    ])
    assert _codes(rules_engine.evaluate(df, default_rules)) == [(1, "ERR_DUP")]


def test_non_finite_and_formatted_numbers_are_type_errors(default_rules):
    df = _df([_row(id=f"A{i}", monto=m) for i, m in enumerate(["inf", "1,200", "NaN", "1e3", "-5", "0"])])
    flagged = [f.row_index for f in rules_engine.evaluate(df, default_rules) if f.code == "ERR_TYPE"]
    assert flagged == [0, 1, 2]  # "1e3", negativos y cero son números válidos para el tipo


def test_findings_are_sorted_and_reproducible(default_rules):
    df = _df([_row(id="A1", cliente=None, monto="x", fecha="bad"), _row(id="A1")])
    first = rules_engine.evaluate(df, default_rules)
    assert _codes(first) == [(0, "ERR_NULL"), (0, "ERR_TYPE"), (0, "ERR_DATE"), (1, "ERR_DUP")]
    assert first == rules_engine.evaluate(df, default_rules)
