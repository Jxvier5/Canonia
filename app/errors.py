"""Excepciones controladas de Canonia.

Cada excepción lleva el ``status_code`` HTTP con el que la API la responde y un
``code`` estable (legible por máquinas). ``app/main.py`` las traduce a:

    {"error": {"code": "...", "message": "...", "details": {...}}}
"""

from __future__ import annotations

from typing import Any


class CanoniaError(Exception):
    """Base de todos los errores controlados."""

    status_code: int = 500
    code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


class RulesError(CanoniaError):
    """El ruleset no existe, no es JSON válido o no cumple el esquema (error de configuración)."""

    status_code = 500
    code = "RULES_INVALID"


class IngestionError(CanoniaError):
    """El archivo recibido no se puede normalizar (vacío, malformado, columnas faltantes...)."""

    status_code = 422
    code = "INGESTION_ERROR"


class UnsupportedFormatError(IngestionError):
    """Extensión / tipo de archivo que Canonia no sabe procesar."""

    status_code = 415
    code = "UNSUPPORTED_FORMAT"


class AIUnavailableError(CanoniaError):
    """Se pidió una extracción por IA (PDF/imagen) pero falta GEMINI_API_KEY."""

    status_code = 422
    code = "GEMINI_API_KEY_MISSING"


class AIExtractionError(CanoniaError):
    """Gemini respondió con error o con una salida que no se pudo interpretar."""

    status_code = 502
    code = "AI_EXTRACTION_FAILED"
