"""Fase 0 y Fase 1: ingesta y normalización canónica.

Todas las fuentes (CSV, JSON, PDF/imagen vía IA) terminan en el mismo DataFrame estándar:

- Encabezados en minúsculas y sin espacios al borde.
- Todas las celdas son ``str`` (recortadas) o ``None`` -> los datos se conservan tal cual llegaron
  y es el motor de reglas quien decide qué es un error de tipo/fecha.
- Índice ``0..n-1`` en el orden recibido (``row_index`` de los hallazgos, sin contar el encabezado).

Esta es la ÚNICA validación de columnas obligatorias del ruleset (``validate_required_columns``).
"""

from __future__ import annotations

import csv
import io
import json
import math
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

import pandas as pd

from app.config import Settings
from app.errors import IngestionError, UnsupportedFormatError
from app.schemas import SourceType
from app.services import ai_service

_CSV_DELIMITERS = (",", ";", "\t", "|")


@dataclass(frozen=True)
class IngestionResult:
    df: pd.DataFrame
    source_type: SourceType


# ------------------------------------------------------------------ punto de entrada


def ingest(
    filename: str,
    content_type: str | None,
    raw_bytes: bytes,
    rules: dict[str, Any],
    settings: Settings,
) -> IngestionResult:
    """Convierte el archivo crudo en el DataFrame canónico y valida las columnas del ruleset."""
    if not raw_bytes or not raw_bytes.strip():
        raise IngestionError("El archivo recibido está vacío.")

    required = list(rules["dataset"]["required_columns"])
    kind, mime = detect_format(filename, content_type)

    if kind == "csv":
        records = _read_csv(raw_bytes)
        source_type: SourceType = "csv"
    elif kind == "json":
        records = _read_json(raw_bytes)
        source_type = "json"
    else:  # "ai" -> Fase 0 (lanza AIUnavailableError sin GEMINI_API_KEY)
        records = ai_service.extract_records(raw_bytes, mime, required, settings)
        source_type = "ai_extracted"

    df = records_to_dataframe(records)
    validate_required_columns(df, required)
    return IngestionResult(df=df, source_type=source_type)


def detect_format(filename: str, content_type: str | None) -> tuple[str, str]:
    """Devuelve ``(tipo, mime)`` con tipo en {"csv", "json", "ai"}. La extensión manda sobre el MIME."""
    suffix = PurePath(filename or "").suffix.lower()
    mime = (content_type or "").split(";")[0].strip().lower()

    if suffix == ".csv":
        return "csv", "text/csv"
    if suffix == ".json":
        return "json", "application/json"
    if suffix in ai_service.AI_EXTENSIONS:
        return "ai", ai_service.AI_EXTENSIONS[suffix]

    # Sin extensión reconocible: probar con el Content-Type declarado.
    if mime in ("text/csv", "application/csv"):
        return "csv", "text/csv"
    if mime == "application/json":
        return "json", mime
    if mime in set(ai_service.AI_EXTENSIONS.values()):
        return "ai", mime

    raise UnsupportedFormatError(
        f"Formato no soportado: '{filename}' ({mime or 'sin content-type'}). "
        "Usa .csv, .json, .pdf, .png, .jpg, .jpeg o .webp.",
        {"filename": filename, "content_type": content_type},
    )


# ------------------------------------------------------------------------- lectores


def _decode(raw_bytes: bytes) -> str:
    """UTF-8 (con o sin BOM); si falla, Latin-1 (nunca falla y es determinista)."""
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw_bytes.decode("latin-1")


def _read_csv(raw_bytes: bytes) -> list[dict[str, Any]]:
    text = _decode(raw_bytes)
    first_line = next((line for line in text.splitlines() if line.strip()), "")
    # Delimitador: el más frecuente en el encabezado (empate -> coma). Soporta CSV de Excel con ';'.
    delimiter = max(_CSV_DELIMITERS, key=lambda d: (first_line.count(d), d == ","))

    try:
        rows = [row for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter) if any(c.strip() for c in row)]
    except csv.Error as exc:
        raise IngestionError(f"CSV malformado: {exc}") from exc
    if not rows:
        raise IngestionError("El CSV no contiene datos.")

    header, body = rows[0], rows[1:]
    for line_no, row in enumerate(body, start=2):
        if len(row) != len(header):
            raise IngestionError(
                f"CSV malformado: la fila {line_no} tiene {len(row)} campos y el encabezado {len(header)}.",
                {"line": line_no},
            )
    return [dict(zip(header, row)) for row in body]


def _read_json(raw_bytes: bytes) -> list[dict[str, Any]]:
    try:
        data = json.loads(_decode(raw_bytes))
    except json.JSONDecodeError as exc:
        raise IngestionError(
            f"JSON malformado (línea {exc.lineno}, columna {exc.colno}): {exc.msg}"
        ) from exc
    if isinstance(data, dict):
        data = data.get("records", data.get("data"))
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise IngestionError(
            'El JSON debe ser un arreglo de objetos o un objeto con la clave "records" (o "data") '
            "que contenga ese arreglo."
        )
    return data


# --------------------------------------------------------------------- normalización


def records_to_dataframe(records: list[dict[str, Any]]) -> pd.DataFrame:
    """Construye el DataFrame canónico (ver docstring del módulo)."""
    if not records:
        raise IngestionError("El archivo no contiene filas de datos.")

    normalized: list[dict[str, str | None]] = []
    columns: list[str] = []
    for index, record in enumerate(records):
        row: dict[str, str | None] = {}
        for key, value in record.items():
            name = str(key).strip().lower()
            if name in row:
                raise IngestionError(
                    f"Columnas duplicadas tras normalizar encabezados: '{name}' (fila {index}).",
                    {"column": name},
                )
            row[name] = normalize_cell(value)
            if name not in columns:
                columns.append(name)
        normalized.append(row)

    if "" in columns:
        raise IngestionError("Hay columnas sin nombre en el encabezado.")

    df = pd.DataFrame(normalized, columns=columns, dtype=object)
    df = df.astype(object).where(df.notna(), None)
    return df.reset_index(drop=True)


def normalize_cell(value: Any) -> str | None:
    """Texto recortado o ``None``. Los números JSON se escriben de forma canónica."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return None
        return "%.15g" % value
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    text = str(value).strip()
    return text or None


def validate_required_columns(df: pd.DataFrame, required_columns: list[str]) -> None:
    """Único punto de validación de columnas obligatorias exigidas por el ruleset."""
    missing = [col for col in required_columns if col not in df.columns]
    if missing:
        raise IngestionError(
            f"Faltan columnas obligatorias exigidas por el ruleset: {', '.join(missing)}.",
            {"missing_columns": missing, "found_columns": list(df.columns)},
        )
