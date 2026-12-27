"""Stage one PDL gzip snapshot for the optional columnar batch pipeline.

Keep physical line numbers so consumers can reconstruct first-seen order even
when a parallel reader schedules the Parquet parts out of order.
"""

from __future__ import annotations

import gzip
import json
import os
from collections.abc import Iterator
from contextlib import closing
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TextIO

import orjson
import pyarrow as pa
import pyarrow.parquet as pq
from isal import igzip, isal_zlib

from app.pdl.config import MAX_ROW_BYTES
from app.pdl.source_reader import SourceCorruptError

FIELDS = ("id", "name", "country", "industry", "locality", "region")
SCHEMA = pa.schema(
    [pa.field("line_number", pa.int64(), nullable=False)]
    + [pa.field(name, pa.string()) for name in FIELDS]
)
ROWS_PER_GROUP = 65_536
GROUPS_PER_FILE = 8
# Bound unusually wide records as well as the usual row count. Each Unicode
# code point occupies at most four bytes before Arrow conversion.
CHARS_PER_GROUP = 16 * 1024 * 1024


def _finish_long_line(first: str, stream: TextIO) -> str | None:
    """Drain one line in pieces. Only non-padding content counts toward the limit."""
    prefix = first.lstrip()
    overflow = False
    while chunk := stream.readline(MAX_ROW_BYTES + 1):
        last = chunk.endswith("\n")
        if not prefix:
            chunk = chunk.lstrip()
        remaining = MAX_ROW_BYTES + 1 - len(prefix)
        prefix += chunk[:remaining]
        if chunk[remaining:].strip():
            overflow = True
        if last:
            break
    return None if overflow else prefix.rstrip()


def _groups(source: Path, counts: dict[str, int]) -> Iterator[pa.Table]:
    columns = [[] for _ in SCHEMA]
    fields = tuple(zip(FIELDS, columns[1:]))
    chars = 0
    limit = MAX_ROW_BYTES + 1
    try:
        with igzip.open(source, "rt", encoding="utf-8", errors="strict") as stream:
            while raw := stream.readline(limit):
                counts["lines_read"] += 1
                if len(raw) == limit and not raw.endswith("\n"):
                    line = _finish_long_line(raw, stream)
                else:
                    line = raw.strip()
                if line == "":
                    continue
                if line is None or (
                    len(line) > MAX_ROW_BYTES // 4
                    and len(line.encode("utf-8")) > MAX_ROW_BYTES
                ):
                    counts["rows_too_large"] += 1
                    continue
                try:
                    record = orjson.loads(line)
                except orjson.JSONDecodeError:
                    # The original reader accepts a few values (e.g. NaN)
                    # that orjson rejects. Keep the same policy on that rare path.
                    try:
                        record = json.loads(line)
                        if isinstance(record, dict):
                            for key in FIELDS:
                                if isinstance(record.get(key), str):
                                    record[key].encode("utf-8")
                    except (ValueError, RecursionError):
                        counts["json_errors"] += 1
                        continue
                if not isinstance(record, dict):
                    counts["json_errors"] += 1
                    continue

                columns[0].append(counts["lines_read"])
                for name, values in fields:
                    value = record.get(name)
                    if value is not None and not isinstance(value, str):
                        # orjson represents integers wider than uint64 as floats.
                        # Recover the exact value before stringifying atypical IDs.
                        if isinstance(value, (float, list, dict)):
                            value = json.loads(line)[name]
                        value = str(value)
                    values.append(value)
                counts["records_parsed"] += 1
                chars += len(line)
                if len(columns[0]) >= ROWS_PER_GROUP or chars >= CHARS_PER_GROUP:
                    yield pa.Table.from_arrays(columns, schema=SCHEMA)
                    for column in columns:
                        column.clear()
                    chars = 0
    except (EOFError, gzip.BadGzipFile, isal_zlib.error) as exc:
        raise SourceCorruptError(
            f"Corrupt or truncated gzip stream after {counts['lines_read']} lines: {exc}"
        ) from exc

    # An empty snapshot still has a readable, typed schema.
    if columns[0] or not counts["records_parsed"]:
        yield pa.Table.from_arrays(columns, schema=SCHEMA)


def stage(source: Path, dest: Path) -> dict[str, int]:
    """Publish a complete snapshot as a new directory, or leave no partial output."""
    if os.path.lexists(dest):
        raise FileExistsError(dest)
    counts = dict.fromkeys(
        (
            "lines_read",
            "records_parsed",
            "rows_too_large",
            "json_errors",
            "files",
            "parquet_bytes",
        ),
        0,
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    # A sibling temporary directory keeps the final rename on one filesystem.
    with TemporaryDirectory(prefix=f".{dest.name}-", dir=dest.parent) as temporary:
        parts = Path(temporary) / "parts"
        parts.mkdir()
        with closing(_groups(source, counts)) as groups:
            for first in groups:
                path = parts / f"part-{counts['files']:05d}.parquet"
                with pq.ParquetWriter(
                    path,
                    SCHEMA,
                    compression="zstd",
                    use_dictionary=["country", "industry", "locality", "region"],
                ) as writer:
                    writer.write_table(first)
                    for group in islice(groups, GROUPS_PER_FILE - 1):
                        writer.write_table(group)
                counts["files"] += 1
                counts["parquet_bytes"] += path.stat().st_size
        if os.path.lexists(dest):
            raise FileExistsError(dest)
        parts.rename(dest)
    return counts
