"""Fase 3: motor estadístico (IQR y Z-Score) con coerción segura.

Orden (diagrama de flujo):

1. Coerción segura: ``pd.to_numeric(..., errors="coerce")`` (lo no numérico pasa a NaN).
2. Filtrado ANTES de calcular métricas: nulos, filas con códigos excluidos (por defecto ``ERR_TYPE``)
   y montos <= 0 (si ``exclude_non_positive``).
3. IQR y Z-Score sobre el subconjunto válido.
4. Los atípicos se reportan como ``WARN_OUTLIER_IQR`` / ``WARN_OUTLIER_ZSCORE`` conservando el
   índice original de la fila.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from app.core.rules_loader import get_statistics_config
from app.schemas import Finding

CODE_IQR = "WARN_OUTLIER_IQR"
CODE_ZSCORE = "WARN_OUTLIER_ZSCORE"
_DECIMALS = 6


@dataclass
class StatsResult:
    findings: list[Finding] = field(default_factory=list)
    valid_rows: int = 0
    details: dict[str, Any] = field(default_factory=dict)


def coerce_numeric(series: pd.Series) -> pd.Series:
    """Coerción segura a float: texto no numérico e infinitos pasan a NaN."""
    numeric = pd.to_numeric(series.astype(object), errors="coerce").astype("float64")
    return numeric.replace([np.inf, -np.inf], np.nan)


def analyze(df: pd.DataFrame, rules: dict[str, Any], findings: list[Finding]) -> StatsResult:
    """Calcula IQR/Z-Score sobre el subconjunto válido de ``statistics.value_column``."""
    cfg = get_statistics_config(rules)
    if cfg is None:
        return StatsResult(details={"status": "disabled", "reason": "El ruleset no define 'statistics'."})

    column = cfg["value_column"]
    raw = df[column]
    values = coerce_numeric(raw)

    # --- Filtrado previo (cada fila se cuenta en una sola causa de exclusión) ---
    mask = pd.Series(True, index=df.index)
    excluded: dict[str, int] = {}

    is_null = raw.isna()
    excluded["null"] = int((mask & is_null).sum())
    mask &= ~is_null

    bad_type = values.isna() & ~is_null  # no numérico 
    excluded["non_numeric"] = int((mask & bad_type).sum())
    mask &= ~bad_type

    excluded["non_positive"] = 0
    if cfg["exclude_non_positive"]:
        non_positive = values <= 0
        excluded["non_positive"] = int((mask & non_positive).sum())
        mask &= ~non_positive

    flagged_rows = {f.row_index for f in findings if f.code in set(cfg["exclude_rows_with_codes"])}
    by_code = df.index.isin(flagged_rows)
    excluded["excluded_by_code"] = int((mask & by_code).sum())
    mask &= ~by_code

    valid = values[mask]
    details: dict[str, Any] = {
        "value_column": column,
        "total_rows": int(len(df)),
        "valid_rows": int(len(valid)),
        "excluded_rows": excluded,
        "min_valid_rows": cfg["min_valid_rows"],
    }

    if len(valid) < cfg["min_valid_rows"]:
        details["status"] = "skipped"
        details["reason"] = (
            f"Datos insuficientes: {len(valid)} fila(s) válida(s), se requieren al menos {cfg['min_valid_rows']}."
        )
        return StatsResult(valid_rows=int(len(valid)), details=details)

    details["status"] = "computed"
    details["mean"] = _num(valid.mean())
    result_findings: list[Finding] = []
    id_column = rules["dataset"].get("id_column")

    # --- IQR ---
    if cfg["iqr"]["enabled"]:
        multiplier = float(cfg["iqr"]["multiplier"])
        q1, q3 = float(valid.quantile(0.25)), float(valid.quantile(0.75))
        iqr = q3 - q1
        lower, upper = q1 - multiplier * iqr, q3 + multiplier * iqr
        details["iqr"] = {
            "q1": _num(q1), "q3": _num(q3), "iqr": _num(iqr), "multiplier": multiplier,
            "lower_bound": _num(lower), "upper_bound": _num(upper),
        }
        for idx in valid.index[(valid < lower) | (valid > upper)]:
            result_findings.append(
                _finding(df, idx, id_column, column, CODE_IQR,
                         f"Valor atípico por IQR: {_fmt(valid[idx])} fuera de [{_fmt(lower)}, {_fmt(upper)}].")
            )
    else:
        details["iqr"] = {"enabled": False}

    # --- Z-Score ---
    if cfg["zscore"]["enabled"]:
        threshold = float(cfg["zscore"]["threshold"])
        mean, std = float(valid.mean()), float(valid.std(ddof=1))
        if not np.isfinite(std) or std == 0:
            details["zscore"] = {"threshold": threshold, "skipped": "desviación estándar nula"}
        else:
            zscores = (valid - mean) / std
            details["zscore"] = {"mean": _num(mean), "std": _num(std), "threshold": threshold}
            for idx in zscores.index[zscores.abs() > threshold]:
                result_findings.append(
                    _finding(df, idx, id_column, column, CODE_ZSCORE,
                             f"Valor atípico por Z-Score: {_fmt(valid[idx])} (z={zscores[idx]:.2f}, umbral ±{threshold:g}).")
                )
    else:
        details["zscore"] = {"enabled": False}

    result_findings.sort(key=lambda f: (f.row_index, f.code))
    return StatsResult(findings=result_findings, valid_rows=int(len(valid)), details=details)


def _finding(df: pd.DataFrame, idx: Any, id_column: str | None, column: str, code: str, message: str) -> Finding:
    record_id = df.at[idx, id_column] if id_column else None
    return Finding(
        row_index=int(idx),
        record_id=None if record_id is None or pd.isna(record_id) else str(record_id),
        code=code,
        severity="WARNING",
        field=column,
        message=message,
    )


def _num(value: float) -> float:
    return round(float(value), _DECIMALS)


def _fmt(value: float) -> str:
    return f"{float(value):.4f}".rstrip("0").rstrip(".")
