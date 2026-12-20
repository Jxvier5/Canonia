"""API de Canonia.

    GET  /health        estado del servicio, ruleset y disponibilidad opcional de IA
    POST /audit/batch   multipart: ``file`` (CSV/JSON/PDF/imagen) + ``offline`` (opcional)

Pipeline (ver README): custodia inicial -> normalización -> reglas -> estadística -> reporte.
"""

from __future__ import annotations

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.core import hashing, report_builder, rules_engine, stats_engine
from app.core.ingestion import ingest
from app.core.rules_loader import load_rules
from app.errors import CanoniaError
from app.schemas import AuditReport, HashesBundle

APP_VERSION = "1.0.0"

app = FastAPI(
    title="Canonia",
    version=APP_VERSION,
    description="Sistema de revisión y verificación automática de datos con apoyo opcional de IA.",
)


@app.exception_handler(CanoniaError)
async def canonia_error_handler(_: Request, exc: CanoniaError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.to_dict())


def run_audit(
    filename: str,
    content_type: str | None,
    raw_bytes: bytes,
    settings: Settings,
    offline: bool = False,
) -> AuditReport:
    """Ejecuta el pipeline completo (independiente de HTTP, reutilizable en pruebas)."""
    # 1. Custodia inicial: bytes crudos + reglas.
    rules_ctx = load_rules(settings.rules_path)
    raw_hash = hashing.raw_file_sha256(raw_bytes)

    # 2. Fase 0/1: ingesta, normalización canónica y hash del payload.
    ingestion = ingest(filename, content_type, raw_bytes, rules_ctx.rules, settings)
    payload_hash = hashing.normalized_payload_sha256(ingestion.df)

    # 3. Fases 2 y 3: motor determinista y estadístico.
    rule_findings = rules_engine.evaluate(ingestion.df, rules_ctx.rules)
    stats = stats_engine.analyze(ingestion.df, rules_ctx.rules, rule_findings)

    # 4. Fase 4: evidencia reproducible.
    return report_builder.build_report(
        source_type=ingestion.source_type,
        rules_ctx=rules_ctx,
        hashes=HashesBundle(
            raw_file_sha256=raw_hash,
            rules_sha256=rules_ctx.sha256,
            normalized_payload_sha256=payload_hash,
        ),
        df=ingestion.df,
        rule_findings=rule_findings,
        stats=stats,
        filename=filename,
        settings=settings,
        offline=offline,
    )


@app.post("/audit/batch", response_model=AuditReport)
async def audit_batch(
    file: UploadFile = File(..., description="CSV, JSON, PDF o imagen (PDF/imagen requieren GEMINI_API_KEY)."),
    offline: bool = Form(False, description="true = fuerza el Markdown determinista aunque exista GEMINI_API_KEY."),
) -> AuditReport:
    raw_bytes = await file.read()
    return run_audit(file.filename or "", file.content_type, raw_bytes, get_settings(), offline)


@app.get("/health")
def health() -> JSONResponse:
    settings = get_settings()
    body: dict[str, object] = {
        "status": "ok",
        "service": "canonia",
        "version": APP_VERSION,
        "gemini_configured": bool(settings.gemini_api_key),
        "rules_path": settings.rules_path,
    }
    try:
        ctx = load_rules(settings.rules_path)
    except CanoniaError as exc:
        body.update(status="degraded", rules_error=exc.message)
        return JSONResponse(status_code=503, content=body)
    body.update(rules_version=ctx.version, rules_sha256=ctx.sha256)
    return JSONResponse(content=body)
