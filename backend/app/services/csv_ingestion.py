"""Pure CSV parsing + per-row validation. No database side effects.

`iter_cleaned_leads` is the true streaming entry point: it reads directly
from a text-mode file object via `csv.reader` (which itself streams lines,
never materializing the whole file) and yields one `CleanedLead` at a time,
so a caller can insert+commit in bounded chunks as rows are parsed, instead
of first collecting every row into a list (Part E.1/E.3 of the Phase 3
closeout -- see app/api/batches.py's `upload_batch`, which drives this
generator directly against a temp file rather than an in-memory string).

`parse_csv` still exists, unchanged in signature and return shape, as a
thin wrapper for callers that want the whole result materialized (existing
tests, and any future caller that doesn't need bounded writes).
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterator, TextIO

from app.core.contact_identity import normalize_email, normalize_status

FIELD_LIMITS = {
    "company_name": 255, "website": 255, "industry": 128,
    "contact_name": 255, "contact_email": 255, "contact_title": 255,
    "company_size": 64, "location": 255, "source": 64, "status": 32,
}
KNOWN_COLUMNS = set(FIELD_LIMITS)
MAPPING_FIELDS = KNOWN_COLUMNS | {"notes", "description", "pain_points", "locality", "region", "country"}
ALIASES = {
    "company": "company_name", "business_name": "company_name", "organization": "company_name",
    "organisation": "company_name", "account_name": "company_name", "email": "contact_email",
    "email_address": "contact_email", "work_email": "contact_email", "contact": "contact_name",
    "full_name": "contact_name", "job_title": "contact_title", "title": "contact_title",
    "employees": "company_size", "employee_count": "company_size", "url": "website", "domain": "website",
    "contact_status": "status", "subscription_status": "status",
}
REQUIRED_COLUMN = "company_name"

# Part E defaults (docs/engineering-log's Phase 3 handoff). Enforced here (row
# count, while parsing) and in the API layer (byte size, while reading the
# upload) -- neither limit is trusted from a client-supplied header alone.
DEFAULT_MAX_ROWS = 50_000
DEFAULT_MAX_ERROR_EXAMPLES = 50


class CSVValidationError(Exception):
    """Whole-file problem: empty file, missing header, or missing required column."""

    def __init__(self, message: str, field_name: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field_name = field_name


@dataclass
class RowError:
    row_number: int
    field: str
    message: str


@dataclass
class CleanedLead:
    company_name: str
    website: str | None = None
    industry: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    contact_title: str | None = None
    company_size: str | None = None
    location: str | None = None
    source: str | None = None
    status: str | None = None
    cleaned_data: dict[str, Any] | None = None


@dataclass
class IngestionResult:
    total_rows: int
    valid_leads: list[CleanedLead] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    # Total invalid-row count, independent of how many RowError *examples*
    # were kept in `errors` (bounded by max_error_examples) -- a file with
    # thousands of bad rows still reports an accurate total, not just the
    # size of the truncated example list.
    total_error_count: int = 0


@dataclass
class StreamParseStats:
    """Mutated in place by `iter_cleaned_leads` as it streams -- read this
    after fully consuming the generator (or after it raises) to get
    row/error counts without needing the generator to also "return" them."""

    total_rows: int = 0
    total_error_count: int = 0
    error_examples: list[RowError] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)
    sample_rows: list[dict[str, str]] = field(default_factory=list)


def _normalize_header(name: str) -> str:
    return re.sub(r"[\s-]+", "_", name.strip().casefold())


def parse_mapping(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}

    def unique(pairs):
        if len({key for key, _ in pairs}) != len(pairs):
            raise CSVValidationError("A source column was mapped twice.")
        return dict(pairs)

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise CSVValidationError("Column mapping must be a JSON object.") from None
    if not isinstance(value, dict) or any(
            not isinstance(target, str) or (target and target not in MAPPING_FIELDS) for target in value.values()):
        raise CSVValidationError("Map each source column to a supported lead field or leave it blank.")
    return value


def _resolve_columns(headers: list[str], mapping: dict[str, str], stats: StreamParseStats) -> list[str]:
    names = [_normalize_header(name) for name in headers]
    if not names or any(not name or "\x00" in name for name in names):
        raise CSVValidationError("Every column needs a header.")
    if len(names) != len(set(names)):
        raise CSVValidationError("Duplicate column headers. Give each column a unique name.")
    if mapping.keys() - set(headers):
        raise CSVValidationError("The mapping refers to a column that is missing from this file.")
    stats.headers = headers
    # An exact match or explicit mapping wins over an alias. Unknown columns
    # stay in cleaned_data for existing callers unless explicitly ignored.
    selected = {header: mapping.get(header, name if name in MAPPING_FIELDS else "")
                for header, name in zip(headers, names)}
    targets = [t for t in selected.values() if t]
    if len(targets) != len(set(targets)):
        raise CSVValidationError("Two columns map to the same lead field. Choose only one source per field.")
    used = set(targets)
    for header, name in zip(headers, names):
        alias = ALIASES.get(name)
        if header not in mapping and alias and alias not in used:
            selected[header] = alias
            used.add(alias)
    stats.mapping = selected
    return [selected[header] or ("" if header in mapping else name) for header, name in zip(headers, names)]


def _validate(row: list[str], columns: list[str]) -> CleanedLead:
    if len(row) != len(columns):
        raise CSVValidationError(f"Expected {len(columns)} columns, found {len(row)}.", "row")
    if any("\x00" in cell for cell in row):
        raise CSVValidationError("Remove the invalid null character.", "row")
    cleaned = {key: cell.strip() or None for key, cell in zip(columns, row) if key}
    if not cleaned.get(REQUIRED_COLUMN):
        raise CSVValidationError("company_name is required. Map a column with company names.", REQUIRED_COLUMN)
    for key, limit in FIELD_LIMITS.items():
        if key != "status" and len(cleaned.get(key) or "") > limit:
            raise CSVValidationError(f"Use at most {limit} characters.", key)
    try:
        cleaned["contact_email"] = normalize_email(cleaned.get("contact_email"))
    except ValueError:
        raise CSVValidationError("Enter a valid email address or leave it blank.", "contact_email") from None
    cleaned["status"] = normalize_status(cleaned.get("status"))
    extras = {k: v for k, v in cleaned.items() if k not in KNOWN_COLUMNS and v is not None}
    return CleanedLead(**{k: cleaned.get(k) for k in KNOWN_COLUMNS}, cleaned_data=extras or None)


def iter_cleaned_leads(
    file_obj: TextIO,
    *,
    max_rows: int | None = DEFAULT_MAX_ROWS,
    max_error_examples: int = DEFAULT_MAX_ERROR_EXAMPLES,
    stats: StreamParseStats | None = None,
    mapping: dict[str, str] | None = None,
    preview: bool = False,
) -> Iterator[CleanedLead]:
    """Stream validated rows. Preview permits remapping an unknown company header."""
    if stats is None:
        stats = StreamParseStats()
    reader = csv.reader(file_obj, strict=True)
    try:
        headers = next(reader, None)
        if not headers:
            raise CSVValidationError("CSV file is empty.")
        columns = _resolve_columns(headers, mapping or {}, stats)
        if REQUIRED_COLUMN not in columns and not preview:
            raise CSVValidationError("Required column 'company_name' is missing.", REQUIRED_COLUMN)
        while True:
            row_number = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                break
            if not any(cell.strip() for cell in row):
                continue
            stats.total_rows += 1
            if max_rows is not None and stats.total_rows > max_rows:
                raise CSVValidationError(f"CSV has more than {max_rows} data rows. Split it into smaller files.")
            if preview and len(stats.sample_rows) < 5:
                stats.sample_rows.append({h: row[i] if i < len(row) else "" for i, h in enumerate(headers)})
            try:
                cleaned = _validate(row, columns)
            except CSVValidationError as error:
                stats.total_error_count += 1
                if len(stats.error_examples) < max_error_examples:
                    stats.error_examples.append(RowError(row_number, error.field_name or "row", error.message))
                continue
            yield cleaned
    except csv.Error:
        raise CSVValidationError(f"Could not parse row {reader.line_num}. Check field size and quotation marks.") from None
    except UnicodeDecodeError:
        raise CSVValidationError("CSV file must be UTF-8 encoded.") from None


def parse_csv(
    raw_text: str,
    *,
    max_rows: int | None = DEFAULT_MAX_ROWS,
    max_error_examples: int = DEFAULT_MAX_ERROR_EXAMPLES,
) -> IngestionResult:
    """Whole-result convenience wrapper around `iter_cleaned_leads`, for
    callers that want everything materialized at once (existing tests; any
    caller not doing bounded/chunked writes). Same signature and return
    shape as before this function was reimplemented on top of the streaming
    generator.

    Raises:
        CSVValidationError: empty file, blank header, missing required
            column, or more data rows than `max_rows`.
    """
    stats = StreamParseStats()
    valid = list(
        iter_cleaned_leads(
            io.StringIO(raw_text),
            max_rows=max_rows,
            max_error_examples=max_error_examples,
            stats=stats,
        )
    )
    return IngestionResult(
        total_rows=stats.total_rows,
        valid_leads=valid,
        errors=stats.error_examples,
        total_error_count=stats.total_error_count,
    )
