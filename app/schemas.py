from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


SourceType = Literal["csv", "json", "ai_extracted"]


class HashesBundle(BaseModel):
    raw_file_sha256: str = Field(..., min_length=64, max_length=64)
    rules_sha256: str = Field(..., min_length=64, max_length=64)
    normalized_payload_sha256: str = Field(..., min_length=64, max_length=64)


class Finding(BaseModel):
    row_index: int = Field(..., ge=0)
    record_id: str | None = None
    code: str
    severity: Literal["ERROR", "WARNING"]
    field: str | None = None
    message: str


class AuditSummary(BaseModel):
    total_rows: int = Field(..., ge=0)
    error_count: int = Field(..., ge=0)
    warning_count: int = Field(..., ge=0)
    valid_stats_rows: int = Field(..., ge=0)


class AuditReport(BaseModel):
    source_type: SourceType
    rules_version: str
    hashes: HashesBundle
    summary: AuditSummary
    findings: list[Finding] = Field(default_factory=list)
    markdown_report: str
    ai_used_for_narrative: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)
