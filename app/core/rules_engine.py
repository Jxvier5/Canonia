"""Fase 2: motor determinista de reglas dinámicas.

Evalúa el DataFrame canónico contra el ruleset cargado y devuelve hallazgos con trazabilidad
por ``row_index`` (0-based, sin contar el encabezado) y ``record_id`` (columna ``dataset.id_column``).

Códigos:
    ERR_NULL  valor vacío en una columna obligatoria
    ERR_TYPE  valor no numérico en una columna numérica
    ERR_DATE  fecha que no cumple ninguno de los formatos permitidos
    ERR_DUP   fila repetida según ``subset`` (se marca cada repetición posterior a la primera)

La severidad, las columnas y los formatos salen del JSON: cambiar el ruleset cambia el resultado
sin tocar código. Los hallazgos salen ordenados por (fila, regla, columna) para ser reproducibles.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from app.core.rules_loader import RULE_CODES, get_rule_config
from app.core.stats_engine import coerce_numeric
from app.schemas import Finding


def evaluate(df: pd.DataFrame, rules: dict[str, Any]) -> list[Finding]:
    """Aplica todas las reglas habilitadas del ruleset."""
    id_column = rules["dataset"].get("id_column")
    ids = df[id_column] if id_column else pd.Series([None] * len(df), index=df.index, dtype=object)

    def make(idx: int, code: str, severity: str, column: str | None, message: str) -> Finding:
        raw_id = ids.iloc[idx]
        return Finding(
            row_index=int(idx),
            record_id=None if raw_id is None or pd.isna(raw_id) else str(raw_id),
            code=code,
            severity=severity,  # type: ignore[arg-type]
            field=column,
            message=message,
        )

    findings: list[Finding] = []

    if (cfg := get_rule_config(rules, "ERR_NULL")) is not None:
        for column in cfg["columns"]:
            for idx in _positions(df[column].isna()):
                findings.append(make(idx, "ERR_NULL", cfg["severity"], column, f"Valor vacío en '{column}'."))

    if (cfg := get_rule_config(rules, "ERR_TYPE")) is not None:
        for column in cfg["numeric_columns"]:
            raw = df[column]
            invalid = coerce_numeric(raw).isna() & raw.notna()
            for idx in _positions(invalid):
                findings.append(
                    make(idx, "ERR_TYPE", cfg["severity"], column,
                         f"Se esperaba un número en '{column}' y llegó '{raw.iloc[idx]}'.")
                )

    if (cfg := get_rule_config(rules, "ERR_DATE")) is not None:
        formats = cfg["formats"]
        for column in cfg["date_columns"]:
            raw = df[column]
            invalid = raw.notna() & ~_valid_dates(raw, formats)
            for idx in _positions(invalid):
                findings.append(
                    make(idx, "ERR_DATE", cfg["severity"], column,
                         f"Fecha inválida en '{column}': '{raw.iloc[idx]}' (formatos permitidos: {', '.join(formats)}).")
                )

    if (cfg := get_rule_config(rules, "ERR_DUP")) is not None:
        subset = cfg["subset"]
        complete = df[subset].notna().all(axis=1)  # una clave con nulos no cuenta como duplicado
        first_seen: dict[tuple[Any, ...], int] = {}
        for idx in _positions(complete):
            key = tuple(df[subset].iloc[idx])
            if key in first_seen:
                label = ", ".join(f"{c}={v}" for c, v in zip(subset, key))
                findings.append(
                    make(idx, "ERR_DUP", cfg["severity"], subset[0],
                         f"Registro duplicado ({label}); primera aparición en la fila {first_seen[key]}.")
                )
            else:
                first_seen[key] = idx

    order = {code: i for i, code in enumerate(RULE_CODES)}
    findings.sort(key=lambda f: (f.row_index, order[f.code], f.field or ""))
    return findings


def _positions(mask: pd.Series) -> list[int]:
    """Posiciones (0..n-1) donde la máscara es verdadera."""
    return [int(i) for i in mask.reset_index(drop=True).to_numpy().nonzero()[0]]


def _valid_dates(series: pd.Series, formats: list[str]) -> pd.Series:
    """True donde el texto cumple al menos uno de los formatos (los nulos dan False)."""
    valid = pd.Series(False, index=series.index)
    text = series.astype(object)
    for fmt in formats:
        parsed = pd.to_datetime(text.where(text.notna(), None), format=fmt, errors="coerce")
        valid |= parsed.notna()
    return valid
