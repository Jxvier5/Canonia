"""Triple integridad SHA-256 de Canonia.

Convención (también documentada en el README):

1. ``raw_file_sha256``            -> bytes crudos del archivo recibido, sin tocar.
2. ``rules_sha256``               -> JSON de reglas canonicalizado (``sort_keys=True``).
3. ``normalized_payload_sha256``  -> DataFrame canónico (solo datos, sin metadatos de corrida).

Los tres hashes son independientes: cambiar la fuente, las reglas o los datos
normalizados altera únicamente el hash que le corresponde.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pandas as pd


def sha256_bytes(data: bytes) -> str:
    """SHA-256 hexadecimal (64 caracteres) de unos bytes."""
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: Any) -> str:
    """Serialización JSON determinista: claves ordenadas, sin espacios, UTF-8 sin escapes."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def raw_file_sha256(raw_bytes: bytes) -> str:
    """Hash 1: bytes crudos tal como llegaron."""
    return sha256_bytes(raw_bytes)


def rules_sha256(rules: dict[str, Any]) -> str:
    """Hash 2: ruleset canonicalizado. El orden de las claves en el archivo no influye."""
    return sha256_bytes(canonical_json(rules).encode("utf-8"))


def canonical_payload(df: pd.DataFrame) -> dict[str, Any]:
    """Representación canónica del DataFrame normalizado.

    - Columnas ordenadas alfabéticamente (el orden del archivo no importa).
    - Filas en el orden recibido (el orden de las filas sí es parte de los datos).
    - Cada celda es ``str`` o ``None``.
    - No incluye nombre de archivo, fecha de corrida, versión de reglas ni formato de origen.
    """
    columns = sorted(str(c) for c in df.columns)
    rows: list[list[str | None]] = []
    for record in df[columns].itertuples(index=False, name=None):
        rows.append([None if _is_null(value) else str(value) for value in record])
    return {"columns": columns, "rows": rows}


def normalized_payload_sha256(df: pd.DataFrame) -> str:
    """Hash 3: payload normalizado (ver ``canonical_payload``)."""
    return sha256_bytes(canonical_json(canonical_payload(df)).encode("utf-8"))


def _is_null(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False
