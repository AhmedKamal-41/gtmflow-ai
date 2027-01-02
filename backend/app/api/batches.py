from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_session
from app.models import Lead, LeadBatch, WorkflowEvent
from app.models.lead_batch import (
    BATCH_STATUS_PARTIAL,
    BATCH_STATUS_UPLOADING,
    INCOMPLETE_BATCH_STATUSES,
)
from app.pdl.config import CSV_MAX_BYTES, CSV_MAX_ROWS
from app.schemas.batch_upload import BatchPreviewResponse, BatchUploadError, BatchUploadResponse
from app.schemas.lead_batch import LeadBatchRead
from app.schemas.pagination import Page
from app.services.csv_ingestion import (
    CSVValidationError,
    CleanedLead,
    parse_mapping,
    StreamParseStats,
    iter_cleaned_leads,
)
from app.services.csv_import import (
    DuplicatePolicy, ImportConflict, Progress, committed_progress, lock_import, row_key, write_chunk,
)
from app.services.pagination import pagination_params, paginate

router = APIRouter(prefix="/api/batches", tags=["batches"])

_READ_CHUNK_SIZE = 1024 * 1024  # 1 MiB
_WRITE_CHUNK_ROWS = 500  # leads inserted + committed per DB transaction


def _stream_upload_to_tempfile(file: UploadFile, max_bytes: int) -> tuple[Path, str]:
    """Keep upload memory bounded and hash the file during the same pass."""
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="File must have a .csv extension.")
    fd, tmp_name = tempfile.mkstemp(suffix=".csv")
    tmp_path = Path(tmp_name)
    total = 0
    hasher = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as f:
            while True:
                chunk = file.file.read(_READ_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"CSV file exceeds the {max_bytes // (1024 * 1024)} MiB "
                            "upload limit. Split it into smaller files."
                        ),
                    )
                hasher.update(chunk)
                f.write(chunk)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    if total == 0:
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="CSV file is empty.")
    return tmp_path, hasher.hexdigest()


def _lead_kwargs(batch_id: UUID, cleaned) -> dict[str, object]:
    kwargs: dict[str, object] = {
        "batch_id": batch_id,
        "company_name": cleaned.company_name,
        "website": cleaned.website,
        "industry": cleaned.industry,
        "contact_name": cleaned.contact_name,
        "contact_email": cleaned.contact_email,
        "contact_title": cleaned.contact_title,
        "company_size": cleaned.company_size,
        "location": cleaned.location,
        "source": cleaned.source,
        "cleaned_data": cleaned.cleaned_data,
    }
    if cleaned.status:
        kwargs["status"] = cleaned.status
    return kwargs


def _errors(stats: StreamParseStats) -> list[BatchUploadError]:
    return [BatchUploadError(**asdict(error)) for error in stats.error_examples]


@router.post("/preview", response_model=BatchPreviewResponse)
def preview_batch(
    file: UploadFile = File(...),
    mapping: str | None = Form(None),
    session: Session = Depends(get_session),
) -> BatchPreviewResponse:
    """Preview the same validation and duplicate rules without storing any leads."""
    path, _ = _stream_upload_to_tempfile(file, CSV_MAX_BYTES)
    try:
        stats = StreamParseStats()
        seen: set[str] = set()
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in iter_cleaned_leads(
                f, max_rows=CSV_MAX_ROWS, max_error_examples=CSV_MAX_ROWS,
                stats=stats, mapping=parse_mapping(mapping), preview=True,
            ):
                seen.add(row_key(row))
        if stats.total_rows == 0:
            raise HTTPException(status_code=422, detail="CSV has no data rows. Add at least one lead.")
        valid = stats.total_rows - stats.total_error_count
        keys = list(seen)
        duplicates = valid - len(keys)
        for start in range(0, len(keys), _WRITE_CHUNK_ROWS):
            subset = keys[start:start + _WRITE_CHUNK_ROWS]
            duplicates += session.scalar(
                select(func.count(func.distinct(Lead.contact_key))).where(Lead.contact_key.in_(subset))
            ) or 0
        return BatchPreviewResponse(
            headers=stats.headers, mapping=stats.mapping, sample_rows=stats.sample_rows,
            total_rows=stats.total_rows, valid_rows=valid, invalid_rows=stats.total_error_count,
            duplicate_rows=duplicates, errors=_errors(stats),
        )
    except CSVValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    finally:
        path.unlink(missing_ok=True)


def _upload_identity(digest: str, mapping: dict[str, str], policy: DuplicatePolicy | None) -> str:
    if not mapping and policy is None:
        return digest  # Original uploads used the SHA-256 of the raw file.
    options = json.dumps([digest, mapping, policy], sort_keys=True).encode()
    return hashlib.sha256(options).hexdigest()


@router.post("/upload", response_model=BatchUploadResponse, status_code=status.HTTP_201_CREATED)
def upload_batch(
    file: UploadFile = File(...),
    batch_name: str | None = Form(None, max_length=255),
    mapping: str | None = Form(None),
    duplicate_policy: DuplicatePolicy | None = Form(None),
    resume_batch_id: UUID | None = Form(None),
    session: Session = Depends(get_session),
) -> BatchUploadResponse:
    """Resume only the specified incomplete import with the original file and options."""
    if batch_name is not None and "\x00" in batch_name:
        raise HTTPException(status_code=400, detail="Remove the invalid null character from the batch name.")
    path, digest = _stream_upload_to_tempfile(file, CSV_MAX_BYTES)
    try:
        columns = parse_mapping(mapping)
        identity = _upload_identity(digest, columns, duplicate_policy)
        if resume_batch_id is not None:
            batch = session.get(LeadBatch, resume_batch_id)
            if batch is None:
                raise HTTPException(status_code=404, detail="This upload could not be found.")
            if batch.status not in INCOMPLETE_BATCH_STATUSES:
                raise HTTPException(
                    status_code=409,
                    detail=f"Batch status is '{batch.status}', not 'partial' or 'uploading'. Nothing to resume.",
                )
            if batch.upload_content_hash == digest and identity != digest:
                # Older uploads had no mapping or duplicate preference. A new
                # client may round-trip the automatic suggestions on retry.
                auto = StreamParseStats()
                with path.open("r", encoding="utf-8-sig", newline="") as probe:
                    next(iter_cleaned_leads(probe, max_rows=CSV_MAX_ROWS, stats=auto), None)
                if all(auto.mapping.get(key) == value for key, value in columns.items()):
                    columns = {}
                    duplicate_policy = None
                    identity = digest
            if batch.upload_content_hash != identity:
                raise HTTPException(
                    status_code=409,
                    detail="This upload does not match the original file and settings. "
                           "Use the same file, column mapping and duplicate handling.",
                )

        # Force header validation and find a usable row before creating a batch.
        probe_stats = StreamParseStats()
        with path.open("r", encoding="utf-8-sig", newline="") as probe:
            first = next(iter_cleaned_leads(probe, max_rows=CSV_MAX_ROWS,
                                            mapping=columns, stats=probe_stats), None)
        if first is None:
            reason = (probe_stats.error_examples[0].message if probe_stats.error_examples
                      else "Add at least one data row.")
            raise HTTPException(status_code=422, detail=f"No valid leads found. {reason}")

        if resume_batch_id is not None:
            batch_id = resume_batch_id
            progress = committed_progress(session, batch_id)
        else:
            batch = LeadBatch(name=batch_name, source="csv", status=BATCH_STATUS_UPLOADING,
                              upload_content_hash=identity)
            session.add(batch)
            session.commit()
            batch_id = batch.id
            progress = Progress()

        previous = progress.valid_rows
        stats = StreamParseStats()
        chunk: list[CleanedLead] = []
        interruption: str | None = None
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as f:
                rows = iter_cleaned_leads(f, max_rows=CSV_MAX_ROWS, stats=stats, mapping=columns)
                try:
                    for index, row in enumerate(rows):
                        if index < previous:
                            continue
                        chunk.append(row)
                        if len(chunk) >= _WRITE_CHUNK_ROWS:
                            progress = write_chunk(
                                session, batch_id, chunk, duplicate_policy, progress, _lead_kwargs,
                            )
                            chunk.clear()
                except CSVValidationError as exc:
                    # Commit the valid prefix already read before the row limit.
                    interruption = exc.message
                if chunk:
                    progress = write_chunk(session, batch_id, chunk, duplicate_policy, progress, _lead_kwargs)
        except ImportConflict:
            raise
        except Exception:
            session.rollback()
            progress = committed_progress(session, batch_id)
            interruption = "The import was interrupted while saving leads."

        batch = lock_import(session, batch_id, progress)
        batch.total_leads = stats.total_rows if duplicate_policy is None else progress.inserted_rows
        batch.processed_leads = progress.inserted_rows
        batch.status = BATCH_STATUS_PARTIAL if interruption else "uploaded"
        summary = dict(total_rows=stats.total_rows, valid_rows=progress.valid_rows,
                       invalid_rows=stats.total_error_count, **asdict(progress))
        session.add(WorkflowEvent(
            batch_id=batch_id, event_type="batch_upload_partial" if interruption else "batch_uploaded",
            event_data={**summary, "mid_stream_error": interruption, "resumed": resume_batch_id is not None,
                        "resumed_from_processed_leads": previous if resume_batch_id is not None else None},
        ))
        session.commit()
        if interruption:
            raise HTTPException(
                status_code=422,
                detail=(f"{interruption} {progress.inserted_rows} rows were already committed to batch "
                        f"{batch_id} before the interruption. This partial import cannot be routed. "
                        f"To resume, use the same file and settings with resume_batch_id={batch_id}."),
            )
        return BatchUploadResponse(batch_id=batch_id, batch_name=batch.name, errors=_errors(stats), **summary)
    except CSVValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    except ImportConflict as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="This import advanced elsewhere. Refresh before retrying.") from exc
    finally:
        path.unlink(missing_ok=True)


def _scored_counts_by_batch(session: Session, batch_ids: list[UUID]) -> dict[UUID, int]:
    """Leads with a current ranking (against the active seller profile), in
    one grouped query for however many batches are on the current page."""
    if not batch_ids:
        return {}
    from app.services.fit_queries import current_ranking_profile, latest_fit_subquery

    latest = latest_fit_subquery(current_ranking_profile(session))
    rows = session.execute(
        select(Lead.batch_id, func.count())
        .select_from(Lead)
        .join(latest, latest.c.lead_id == Lead.id)
        .where(Lead.batch_id.in_(batch_ids))
        .group_by(Lead.batch_id)
    ).all()
    return {batch_id: count for batch_id, count in rows}


@router.get("", response_model=Page[LeadBatchRead])
def list_batches(
    pagination: tuple[int, int] = Depends(pagination_params),
    session: Session = Depends(get_session),
) -> Page[LeadBatchRead]:
    limit, offset = pagination
    stmt = select(LeadBatch).order_by(LeadBatch.created_at.desc(), LeadBatch.id.desc())
    page = paginate(session, stmt, limit=limit, offset=offset, schema=LeadBatchRead)
    scored_counts = _scored_counts_by_batch(session, [item.id for item in page.items])
    for item in page.items:
        item.scored_leads = scored_counts.get(item.id, 0)
    return page


@router.get("/{batch_id}", response_model=LeadBatchRead)
def get_batch(batch_id: UUID, session: Session = Depends(get_session)) -> LeadBatchRead:
    batch = session.get(LeadBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    result = LeadBatchRead.model_validate(batch)
    result.scored_leads = _scored_counts_by_batch(session, [batch.id]).get(batch.id, 0)
    return result
