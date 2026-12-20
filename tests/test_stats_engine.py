"""IQR / Z-Score y aislamiento frente a ERR_TYPE, nulos y montos <= 0."""

from __future__ import annotations

import pandas as pd

from app.core import rules_engine, stats_engine
from app.core.ingestion import records_to_dataframe

NORMAL = [100, 110, 120, 130, 140, 150, 160, 170, 180, 190, 200, 210]


def _df(amounts: list, ids: list[str] | None = None) -> pd.DataFrame:
    rows = [
        {"id": (ids[i] if ids else f"R{i}"), "fecha": "2024-01-01", "cliente": "x", "categoria": "c",
         "monto": None if a is None else str(a)}
        for i, a in enumerate(amounts)
    ]
    return records_to_dataframe(rows)


def _run(df, rules):
    return stats_engine.analyze(df, rules, rules_engine.evaluate(df, rules))


def test_flags_outlier_with_iqr_and_zscore_keeping_original_index(default_rules):
    amounts = [*NORMAL[:5], 90000, *NORMAL[5:]]
    result = _run(_df(amounts), default_rules)
    flagged = {(f.row_index, f.code) for f in result.findings}
    assert flagged == {(5, "WARN_OUTLIER_IQR"), (5, "WARN_OUTLIER_ZSCORE")}
    assert all(f.severity == "WARNING" and f.record_id == "R5" and f.field == "monto" for f in result.findings)
    assert result.details["status"] == "computed" and result.valid_rows == len(amounts)


def test_clean_data_has_no_findings(default_rules):
    assert _run(_df(NORMAL), default_rules).findings == []


def test_err_type_nulls_and_non_positive_are_isolated_before_metrics(default_rules):
    dirty = [*NORMAL, "abc", None, -50, 0]
    clean = _run(_df(NORMAL), default_rules)
    result = _run(_df(dirty), default_rules)
    # Las filas basura no cambian ninguna métrica ni generan atípicos
    assert result.details["mean"] == clean.details["mean"]
    assert result.details["iqr"] == clean.details["iqr"]
    assert result.findings == [] and result.valid_rows == len(NORMAL)
    assert result.details["excluded_rows"] == {
        "null": 1, "non_numeric": 1, "non_positive": 2, "excluded_by_code": 0,
    }


def test_non_positive_can_be_kept_via_rules(default_rules):
    default_rules["statistics"]["exclude_non_positive"] = False
    result = _run(_df([*NORMAL, -50]), default_rules)
    assert result.valid_rows == len(NORMAL) + 1
    assert result.details["excluded_rows"]["non_positive"] == 0


def test_exclude_rows_with_codes_is_configurable(default_rules):
    default_rules["statistics"]["exclude_rows_with_codes"] = ["ERR_TYPE", "ERR_DUP"]
    ids = [f"R{i}" for i in range(len(NORMAL))] + ["R0"]  # última fila duplica a R0
    result = _run(_df([*NORMAL, 150], ids), default_rules)
    assert result.valid_rows == len(NORMAL)
    assert result.details["excluded_rows"]["excluded_by_code"] == 1


def test_insufficient_rows_skips_calculation(default_rules):
    result = _run(_df([100, 200, 300]), default_rules)
    assert result.details["status"] == "skipped" and result.findings == [] and result.valid_rows == 3


def test_zero_variance_skips_zscore_but_does_not_crash(default_rules):
    result = _run(_df([100] * 6), default_rules)
    assert result.findings == []
    assert "skipped" in result.details["zscore"]


def test_methods_can_be_disabled_and_tuned(default_rules):
    amounts = [*NORMAL[:5], 90000, *NORMAL[5:]]
    default_rules["statistics"]["zscore"]["enabled"] = False
    only_iqr = {f.code for f in _run(_df(amounts), default_rules).findings}
    assert only_iqr == {"WARN_OUTLIER_IQR"}

    default_rules["statistics"]["iqr"]["enabled"] = False
    default_rules["statistics"]["zscore"] = {"enabled": True, "threshold": 2.0}
    only_z = {f.code for f in _run(_df(amounts), default_rules).findings}
    assert only_z == {"WARN_OUTLIER_ZSCORE"}


def test_statistics_block_is_optional(default_rules):
    del default_rules["statistics"]
    result = _run(_df(NORMAL), default_rules)
    assert result.details["status"] == "disabled" and result.findings == []


def test_coerce_numeric_is_safe():
    series = pd.Series(["1", "2.5", "x", None, "inf", "-inf"], dtype=object)
    out = stats_engine.coerce_numeric(series)
    assert out.tolist()[:2] == [1.0, 2.5] and out.iloc[2:].isna().all()
