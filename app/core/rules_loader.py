"""Carga y validación del ruleset (``rules/default_rules.json`` o ``RULES_PATH``).

El ruleset se lee en cada petición: editar el JSON surte efecto sin reiniciar el servicio.
Cualquier problema de esquema se reporta de una sola vez (lista completa) en ``RulesError``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.hashing import rules_sha256
from app.errors import RulesError

RULE_CODES: tuple[str, ...] = ("ERR_NULL", "ERR_TYPE", "ERR_DATE", "ERR_DUP")
SEVERITIES: tuple[str, ...] = ("ERROR", "WARNING")

# Parámetros obligatorios por regla (además de los comunes ``enabled`` y ``severity``).
_RULE_LIST_PARAMS: dict[str, tuple[str, ...]] = {
    "ERR_NULL": ("columns",),
    "ERR_TYPE": ("numeric_columns",),
    "ERR_DATE": ("date_columns", "formats"),
    "ERR_DUP": ("subset",),
}
# Parámetros que deben ser columnas del dataset.
_RULE_COLUMN_PARAMS: dict[str, tuple[str, ...]] = {
    "ERR_NULL": ("columns",),
    "ERR_TYPE": ("numeric_columns",),
    "ERR_DATE": ("date_columns",),
    "ERR_DUP": ("subset",),
}

STATS_DEFAULTS: dict[str, Any] = {
    "min_valid_rows": 4,
    "exclude_non_positive": True,
    "exclude_rows_with_codes": ["ERR_TYPE"],
    "iqr": {"enabled": True, "multiplier": 1.5},
    "zscore": {"enabled": True, "threshold": 3.0},
}


@dataclass(frozen=True)
class RulesContext:
    """Ruleset validado + metadatos de custodia."""

    rules: dict[str, Any]
    version: str
    sha256: str
    path: str


# --------------------------------------------------------------------------- carga


def load_rules(path: str | Path) -> RulesContext:
    """Lee, valida y hashea el ruleset ubicado en ``path``."""
    file_path = Path(path)
    if not file_path.is_file():
        raise RulesError(f"No se encontró el archivo de reglas: {file_path}", {"path": str(file_path)})
    try:
        text = file_path.read_bytes().decode("utf-8-sig")
        rules = json.loads(text)
    except UnicodeDecodeError as exc:
        raise RulesError(f"El archivo de reglas no es UTF-8 válido: {exc}", {"path": str(file_path)}) from exc
    except json.JSONDecodeError as exc:
        raise RulesError(
            f"El archivo de reglas no es JSON válido (línea {exc.lineno}, columna {exc.colno}): {exc.msg}",
            {"path": str(file_path)},
        ) from exc
    return load_rules_from_dict(rules, source=str(file_path))


def load_rules_from_dict(rules: Any, source: str = "<memory>") -> RulesContext:
    """Valida un ruleset ya parseado (útil para pruebas) y calcula su hash canónico."""
    problems = validate_rules(rules)
    if problems:
        raise RulesError(
            f"El ruleset es inválido ({len(problems)} problema(s)).",
            {"path": source, "problems": problems},
        )
    return RulesContext(
        rules=rules,
        version=str(rules["rules_version"]),
        sha256=rules_sha256(rules),
        path=source,
    )


# ----------------------------------------------------------------------- validación


def validate_rules(rules: Any) -> list[str]:
    """Devuelve la lista de problemas del ruleset (vacía si es válido)."""
    problems: list[str] = []
    if not isinstance(rules, dict):
        return ["La raíz del ruleset debe ser un objeto JSON."]

    version = rules.get("rules_version")
    if not isinstance(version, str) or not version.strip():
        problems.append("'rules_version' es obligatorio y debe ser un texto no vacío.")

    columns = _validate_dataset(rules.get("dataset"), problems)
    _validate_rules_block(rules.get("rules"), columns, problems)
    if "statistics" in rules:
        _validate_statistics(rules["statistics"], columns, problems)
    return problems


def _validate_dataset(dataset: Any, problems: list[str]) -> list[str]:
    if not isinstance(dataset, dict):
        problems.append("'dataset' es obligatorio y debe ser un objeto.")
        return []
    required = dataset.get("required_columns")
    if not _is_str_list(required) or not required:
        problems.append("'dataset.required_columns' debe ser una lista no vacía de textos.")
        return []
    columns: list[str] = list(required)
    if len(set(columns)) != len(columns):
        problems.append("'dataset.required_columns' contiene columnas repetidas.")
    for col in columns:
        if col != col.strip().lower() or not col:
            problems.append(
                f"La columna '{col}' debe escribirse en minúsculas y sin espacios al borde "
                "(la ingesta normaliza los encabezados así)."
            )
    id_column = dataset.get("id_column")
    if id_column is not None and id_column not in columns:
        problems.append("'dataset.id_column' debe ser una de las 'required_columns'.")
    return columns


def _validate_rules_block(block: Any, columns: list[str], problems: list[str]) -> None:
    if not isinstance(block, dict):
        problems.append("'rules' es obligatorio y debe ser un objeto.")
        return
    for code, cfg in block.items():
        if code not in RULE_CODES:
            problems.append(f"Regla desconocida '{code}'. Permitidas: {', '.join(RULE_CODES)}.")
            continue
        if not isinstance(cfg, dict):
            problems.append(f"'rules.{code}' debe ser un objeto.")
            continue
        if "enabled" in cfg and not isinstance(cfg["enabled"], bool):
            problems.append(f"'rules.{code}.enabled' debe ser true o false.")
        if cfg.get("severity", "ERROR") not in SEVERITIES:
            problems.append(f"'rules.{code}.severity' debe ser 'ERROR' o 'WARNING'.")
        for param in _RULE_LIST_PARAMS[code]:
            value = cfg.get(param)
            if not _is_str_list(value) or not value:
                problems.append(f"'rules.{code}.{param}' debe ser una lista no vacía de textos.")
        for param in _RULE_COLUMN_PARAMS[code]:
            value = cfg.get(param)
            if _is_str_list(value):
                unknown = [c for c in value if c not in columns]
                if unknown:
                    problems.append(
                        f"'rules.{code}.{param}' referencia columnas fuera de 'required_columns': {unknown}."
                    )


def _validate_statistics(stats: Any, columns: list[str], problems: list[str]) -> None:
    if not isinstance(stats, dict):
        problems.append("'statistics' debe ser un objeto.")
        return
    if stats.get("value_column") not in columns:
        problems.append("'statistics.value_column' es obligatorio y debe ser una de las 'required_columns'.")
    min_rows = stats.get("min_valid_rows", STATS_DEFAULTS["min_valid_rows"])
    if isinstance(min_rows, bool) or not isinstance(min_rows, int) or min_rows < 2:
        problems.append("'statistics.min_valid_rows' debe ser un entero >= 2.")
    if not isinstance(stats.get("exclude_non_positive", True), bool):
        problems.append("'statistics.exclude_non_positive' debe ser true o false.")
    codes = stats.get("exclude_rows_with_codes", STATS_DEFAULTS["exclude_rows_with_codes"])
    if not _is_str_list(codes) or any(c not in RULE_CODES for c in codes):
        problems.append(f"'statistics.exclude_rows_with_codes' debe ser una lista con códigos de {RULE_CODES}.")
    for method, param in (("iqr", "multiplier"), ("zscore", "threshold")):
        cfg = stats.get(method, {})
        if not isinstance(cfg, dict):
            problems.append(f"'statistics.{method}' debe ser un objeto.")
            continue
        if not isinstance(cfg.get("enabled", True), bool):
            problems.append(f"'statistics.{method}.enabled' debe ser true o false.")
        value = cfg.get(param, STATS_DEFAULTS[method][param])
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            problems.append(f"'statistics.{method}.{param}' debe ser un número > 0.")


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


# ----------------------------------------------------------------- accesos con defaults


def get_rule_config(rules: dict[str, Any], code: str) -> dict[str, Any] | None:
    """Configuración de una regla si existe y está habilitada; ``None`` en otro caso."""
    cfg = rules.get("rules", {}).get(code)
    if not isinstance(cfg, dict) or not cfg.get("enabled", True):
        return None
    return {**cfg, "severity": cfg.get("severity", "ERROR")}


def get_statistics_config(rules: dict[str, Any]) -> dict[str, Any] | None:
    """Configuración estadística con defaults aplicados; ``None`` si el bloque no existe."""
    stats = rules.get("statistics")
    if not isinstance(stats, dict):
        return None
    return {
        "value_column": stats["value_column"],
        "min_valid_rows": stats.get("min_valid_rows", STATS_DEFAULTS["min_valid_rows"]),
        "exclude_non_positive": stats.get("exclude_non_positive", STATS_DEFAULTS["exclude_non_positive"]),
        "exclude_rows_with_codes": list(
            stats.get("exclude_rows_with_codes", STATS_DEFAULTS["exclude_rows_with_codes"])
        ),
        "iqr": {**STATS_DEFAULTS["iqr"], **stats.get("iqr", {})},
        "zscore": {**STATS_DEFAULTS["zscore"], **stats.get("zscore", {})},
    }
