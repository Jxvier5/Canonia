"""Integración opcional con Gemini (``google-genai``).

Canonia es *offline-first*: este módulo solo se usa cuando hace falta, y nunca decide
nada determinista (hashes, reglas, estadística). Dos usos:

1. ``extract_records``  -> Fase 0: PDF/imagen -> lista de registros (JSON).
   Sin ``GEMINI_API_KEY`` lanza ``AIUnavailableError`` (HTTP 422).
2. ``write_narrative``  -> Fase 4: redacta el Markdown ejecutivo leyendo SOLO el JSON técnico.
   Sin ``GEMINI_API_KEY`` el llamador usa la plantilla determinista.

``google.genai`` se importa de forma perezosa para que el resto del sistema funcione sin él.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.config import Settings
from app.errors import AIExtractionError, AIUnavailableError

# Extensiones que requieren IA para extraer la tabla -> MIME enviado a Gemini.
AI_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

_EXTRACTION_PROMPT = """Eres un extractor de tablas. Lee el documento adjunto y extrae TODAS las filas de datos.
Devuelve ÚNICAMENTE un arreglo JSON (sin texto adicional ni bloques de código) donde cada elemento es un
objeto con estas claves exactas: {columns}.
Reglas:
- Copia cada valor tal como aparece en el documento: no corrijas, no calcules, no inventes.
- Si una celda está vacía o ilegible, usa null.
- Si el documento tiene columnas adicionales, inclúyelas también con su nombre en minúsculas.
- Si no encuentras ninguna tabla, devuelve [].
"""

_NARRATIVE_PROMPT = """Eres redactor de informes de auditoría de datos. A continuación recibes un reporte técnico en JSON.
Redacta un resumen ejecutivo en Markdown, en español, usando EXCLUSIVAMENTE la información de ese JSON.
Reglas estrictas:
- No inventes cifras, filas ni hallazgos que no estén en el JSON.
- No incluyas ni modifiques los hashes: se agregan por separado.
- Estructura obligatoria: '## Resumen ejecutivo', '## Hallazgos principales', '## Recomendaciones'.
- Sé breve (máximo ~250 palabras) y concreto; menciona códigos y filas cuando aporten.

REPORTE TÉCNICO (JSON):
{report_json}
"""


def has_api_key(settings: Settings) -> bool:
    return bool(settings.gemini_api_key)


def _client(settings: Settings) -> Any:
    if not settings.gemini_api_key:
        raise AIUnavailableError(
            "Este archivo requiere extracción por IA (PDF/imagen) y GEMINI_API_KEY no está configurada. "
            "Define GEMINI_API_KEY o sube un CSV/JSON.",
            {"hint": "Los formatos CSV y JSON funcionan 100% offline."},
        )
    try:
        from google import genai  # import perezoso
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise AIExtractionError("No se pudo importar el SDK 'google-genai'.") from exc
    return genai.Client(api_key=settings.gemini_api_key)


def extract_records(
    raw_bytes: bytes, mime_type: str, required_columns: list[str], settings: Settings
) -> list[dict[str, Any]]:
    """Fase 0: extrae registros de un PDF/imagen con Gemini."""
    client = _client(settings)  # lanza AIUnavailableError si falta la key
    try:
        from google.genai import types

        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=[
                types.Part.from_bytes(data=raw_bytes, mime_type=mime_type),
                _EXTRACTION_PROMPT.format(columns=", ".join(required_columns)),
            ],
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0),
        )
        text = response.text
    except Exception as exc:  # el SDK lanza varios tipos de error de red/cuota
        raise AIExtractionError(f"Falló la llamada a Gemini: {exc}") from exc

    if not text:
        raise AIExtractionError("Gemini devolvió una respuesta vacía.")
    return parse_records_json(text)


def parse_records_json(text: str) -> list[dict[str, Any]]:
    """Interpreta la salida JSON de Gemini (tolera bloques ```json y {"records": [...]})."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AIExtractionError("La salida de Gemini no es JSON válido.", {"error": str(exc)}) from exc
    if isinstance(data, dict):
        data = data.get("records", data.get("data"))
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise AIExtractionError("La salida de Gemini debe ser un arreglo de objetos JSON.")
    return data


def write_narrative(technical_report: dict[str, Any], settings: Settings) -> str:
    """Fase 4: redacta el Markdown ejecutivo a partir del JSON técnico (solo lectura)."""
    client = _client(settings)
    prompt = _NARRATIVE_PROMPT.format(
        report_json=json.dumps(technical_report, ensure_ascii=False, sort_keys=True, indent=2)
    )
    try:
        from google.genai import types

        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0),
        )
        text = response.text
    except Exception as exc:
        raise AIExtractionError(f"Falló la redacción con Gemini: {exc}") from exc
    if not text or not text.strip():
        raise AIExtractionError("Gemini devolvió una redacción vacía.")
    return text.strip()
