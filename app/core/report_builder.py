"""Fase 4: generación de evidencia reproducible.

1. Reporte técnico JSON (``AuditReport``): triple hash + hallazgos + resumen. Es la fuente de verdad.
2. Markdown ejecutivo:
   - Con ``GEMINI_API_KEY`` (y sin ``offline``): la IA redacta leyendo SOLO el JSON técnico.
     La sección de evidencia (hashes y veredicto) se anexa siempre de forma determinista.
   - Sin API key, en modo offline, o si la IA falla: plantilla determinista
     (``ai_used_for_narrative=False``).

El reporte no incluye marcas de tiempo: mismo archivo + mismas reglas = mismo reporte.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import pandas as pd

from app.config import Settings
from app.core.rules_loader import RULE_CODES, RulesContext
from app.core.stats_engine import CODE_IQR, CODE_ZSCORE, StatsResult
from app.schemas import AuditReport, AuditSummary, Finding, HashesBundle, SourceType
from app.services import ai_service

MAX_FINDINGS_IN_MARKDOWN = 25
MAX_FINDINGS_IN_AI_PROMPT = 100

_CODE_ORDER = {code: i for i, code in enumerate((*RULE_CODES, CODE_IQR, CODE_ZSCORE))}
_CODE_DESCRIPTIONS = {
    "ERR_NULL": "Valor vacío en columna obligatoria",
    "ERR_TYPE": "Valor no numérico en columna numérica",
    "ERR_DATE": "Fecha con formato inválido",
    "ERR_DUP": "Registro duplicado",
    CODE_IQR: "Valor atípico (rango intercuartílico)",
    CODE_ZSCORE: "Valor atípico (Z-Score)",
}
_STATUS_LABELS = {
    "PASS": "APROBADO: sin errores ni advertencias.",
    "PASS_WITH_WARNINGS": "APROBADO CON ADVERTENCIAS: sin errores, pero hay valores atípicos u observaciones.",
    "FAIL": "RECHAZADO: el lote contiene errores que deben corregirse.",
}


def build_report(
    *,
    source_type: SourceType,
    rules_ctx: RulesContext,
    hashes: HashesBundle,
    df: pd.DataFrame,
    rule_findings: list[Finding],
    stats: StatsResult,
    filename: str,
    settings: Settings,
    offline: bool = False,
) -> AuditReport:
    findings = sorted(
        [*rule_findings, *stats.findings],
        key=lambda f: (f.row_index, _CODE_ORDER.get(f.code, 99), f.field or ""),
    )
    error_count = sum(1 for f in findings if f.severity == "ERROR")
    warning_count = len(findings) - error_count
    status = "FAIL" if error_count else ("PASS_WITH_WARNINGS" if warning_count else "PASS")

    summary = AuditSummary(
        total_rows=int(len(df)),
        error_count=error_count,
        warning_count=warning_count,
        valid_stats_rows=stats.valid_rows,
    )
    counts = Counter(f.code for f in findings)
    extra: dict[str, Any] = {
        "status": status,
        "run": {"filename": filename, "columns": sorted(str(c) for c in df.columns)},
        "rules": {"path": rules_ctx.path, "description": rules_ctx.rules.get("description", "")},
        "finding_counts": {code: counts[code] for code in sorted(counts, key=lambda c: _CODE_ORDER.get(c, 99))},
        "statistics": stats.details,
    }

    report = AuditReport(
        source_type=source_type,
        rules_version=rules_ctx.version,
        hashes=hashes,
        summary=summary,
        findings=findings,
        markdown_report="",
        ai_used_for_narrative=False,
        extra=extra,
    )
    report.markdown_report = render_markdown_offline(report)

    if not offline and ai_service.has_api_key(settings):
        _try_ai_narrative(report, settings)
    return report


# ------------------------------------------------------------------------ narrativa IA


def _try_ai_narrative(report: AuditReport, settings: Settings) -> None:
    """Reemplaza el Markdown por la redacción de la IA; ante cualquier fallo conserva la plantilla."""
    technical = report.model_dump(exclude={"markdown_report"})
    technical["findings"] = technical["findings"][:MAX_FINDINGS_IN_AI_PROMPT]
    try:
        narrative = ai_service.write_narrative(technical, settings)
    except Exception as exc:  # cualquier fallo de IA degrada a la plantilla determinista
        report.extra["narrative_fallback_reason"] = f"{type(exc).__name__}: {exc}"
        return
    report.markdown_report = "\n\n".join(
        ["# Reporte de auditoría de datos — Canonia", narrative, _evidence_section(report)]
    )
    report.ai_used_for_narrative = True


# ----------------------------------------------------------------- Markdown determinista


def render_markdown_offline(report: AuditReport) -> str:
    """Plantilla determinista (sin IA) del reporte ejecutivo."""
    s, extra = report.summary, report.extra
    lines = [
        "# Reporte de auditoría de datos — Canonia",
        "",
        f"**Veredicto:** {_STATUS_LABELS[extra['status']]}",
        "",
        "## Resumen",
        "",
        f"- Archivo: `{extra['run']['filename']}` (origen: `{report.source_type}`)",
        f"- Versión de reglas: `{report.rules_version}`",
        f"- Filas analizadas: **{s.total_rows}**",
        f"- Errores: **{s.error_count}** | Advertencias: **{s.warning_count}**",
        f"- Filas válidas para estadística: **{s.valid_stats_rows}**",
        "",
        "## Hallazgos por código",
        "",
    ]
    counts: dict[str, int] = extra["finding_counts"]
    if counts:
        lines += ["| Código | Descripción | Cantidad |", "|---|---|---:|"]
        lines += [f"| `{code}` | {_CODE_DESCRIPTIONS.get(code, '')} | {n} |" for code, n in counts.items()]
    else:
        lines.append("Sin hallazgos.")

    if report.findings:
        shown = report.findings[:MAX_FINDINGS_IN_MARKDOWN]
        lines += ["", "## Detalle de hallazgos", "", "| Fila | ID | Código | Campo | Mensaje |", "|---:|---|---|---|---|"]
        lines += [
            f"| {f.row_index} | {_cell(f.record_id)} | `{f.code}` | {_cell(f.field)} | {_cell(f.message)} |"
            for f in shown
        ]
        hidden = len(report.findings) - len(shown)
        if hidden > 0:
            lines += ["", f"_… y {hidden} hallazgo(s) más en el campo `findings` del JSON._"]

    lines += ["", "## Estadística", ""]
    lines += _stats_lines(extra["statistics"])
    lines += ["", _evidence_section(report)]
    return "\n".join(lines)


def _stats_lines(stats: dict[str, Any]) -> list[str]:
    status = stats.get("status")
    if status == "disabled":
        return [f"No aplicada: {stats.get('reason', 'sin configuración')}"]
    excluded = ", ".join(f"{k}={v}" for k, v in stats.get("excluded_rows", {}).items())
    lines = [
        f"- Columna analizada: `{stats.get('value_column')}`",
        f"- Filas válidas: {stats.get('valid_rows')} de {stats.get('total_rows')} (excluidas: {excluded})",
    ]
    if status == "skipped":
        lines.append(f"- No calculada: {stats.get('reason')}")
        return lines
    lines.append(f"- Media: {stats.get('mean')}")
    iqr = stats.get("iqr", {})
    if "q1" in iqr:
        lines.append(
            f"- IQR: Q1={iqr['q1']}, Q3={iqr['q3']}, rango permitido [{iqr['lower_bound']}, {iqr['upper_bound']}] "
            f"(multiplicador {iqr['multiplier']:g})"
        )
    z = stats.get("zscore", {})
    if "std" in z:
        lines.append(f"- Z-Score: desviación estándar={z['std']}, umbral ±{z['threshold']:g}")
    elif "skipped" in z:
        lines.append(f"- Z-Score no calculado: {z['skipped']}")
    return lines


def _evidence_section(report: AuditReport) -> str:
    h = report.hashes
    return "\n".join(
        [
            "## Evidencia de integridad (SHA-256)",
            "",
            "| Hash | Valor |",
            "|---|---|",
            f"| `raw_file_sha256` | `{h.raw_file_sha256}` |",
            f"| `rules_sha256` | `{h.rules_sha256}` |",
            f"| `normalized_payload_sha256` | `{h.normalized_payload_sha256}` |",
            "",
            f"Versión de reglas: `{report.rules_version}` · Veredicto: **{report.extra['status']}**",
        ]
    )


def _cell(value: str | None) -> str:
    return (value or "—").replace("|", "\\|").replace("\n", " ")
