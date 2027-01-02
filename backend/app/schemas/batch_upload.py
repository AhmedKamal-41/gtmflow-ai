from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field


class BatchUploadError(BaseModel):
    row_number: int
    field: str
    message: str


class ImportSummary(BaseModel):
    total_rows: int
    valid_rows: int
    invalid_rows: int
    duplicate_rows: int = 0
    errors: list[BatchUploadError] = Field(default_factory=list)


class BatchPreviewResponse(ImportSummary):
    headers: list[str]
    mapping: dict[str, str]
    sample_rows: list[dict[str, str]]


class BatchUploadResponse(ImportSummary):
    batch_id: UUID
    batch_name: str | None = None
    inserted_rows: int = 0
    skipped_rows: int = 0
    merged_rows: int = 0
