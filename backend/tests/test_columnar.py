"""Small local fixture tests for optional PDL columnar staging."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from app.pdl.config import MAX_ROW_BYTES
from app.pdl.source_reader import ScanStats, SourceCorruptError, iter_source_records

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")
pytest.importorskip("orjson")
pytest.importorskip("isal.igzip")

from app.pdl import columnar


def _source(directory: Path, raw: str) -> Path:
    source = directory / "companies.json.gz"
    source.write_bytes(gzip.compress(raw.encode("utf-8")))
    return source


def test_stage_keeps_order_duplicates_and_raw_values(tmp_path, monkeypatch):
    monkeypatch.setattr(columnar, "ROWS_PER_GROUP", 2)
    monkeypatch.setattr(columnar, "GROUPS_PER_FILE", 2)
    company = {
        "id": "0007",
        "name": "  Clinique Étoile  ",
        "country": "FRANCE",
        "industry": "Other",
        "locality": "Paris",
        "region": None,
        "irrelevant": "discard",
    }
    records = [
        company,
        company,
        {},
        {"id": 2**80, "name": False, "locality": 0},
        {"name": "", "country": None, "industry": ["One", "Two"], "region": {"x": 1}},
    ]
    raw = "\n\n".join(json.dumps(row, ensure_ascii=False) for row in records)
    source = _source(tmp_path, raw)
    dest = tmp_path / "nested" / "snapshot"
    result = columnar.stage(source, dest)
    parts = sorted(dest.glob("*.parquet"))
    assert result == {
        "lines_read": 9,
        "records_parsed": 5,
        "rows_too_large": 0,
        "json_errors": 0,
        "files": 2,
        "parquet_bytes": sum(part.stat().st_size for part in parts),
    }
    assert [pq.read_metadata(p).num_row_groups for p in parts] == [2, 1]
    assert all(
        pq.read_metadata(p).row_group(0).column(0).compression == "ZSTD" for p in parts
    )
    table = pa.concat_tables([pq.read_table(p) for p in parts])
    fields = ("id", "name", "country", "industry", "locality", "region")
    assert table.column_names == ["line_number", *fields]
    assert table.schema.types == [pa.int64(), *[pa.string() for _ in fields]]
    assert table.to_pylist() == [
        {
            "line_number": number,
            **{k: None if row.get(k) is None else str(row[k]) for k in fields},
        }
        for number, row in zip([1, 3, 5, 7, 9], records)
    ]


def test_row_limits_and_errors_match_streaming_reader(tmp_path):
    padding = " " * (MAX_ROW_BYTES * 3)
    exact = '{"id":"' + "é" * ((MAX_ROW_BYTES - 10) // 2) + 'x"}'
    assert len(exact.encode()) == MAX_ROW_BYTES
    lines = [
        padding,
        f'{padding}{{"name":"first"}}{padding}',
        exact,
        exact.replace("x", "xx"),
        "bad json",
        "[]",
        "null",
        '{"large":"' + ("x" * MAX_ROW_BYTES * 5) + '"}',
        '{"id":"last"}',
    ]
    source = _source(tmp_path, "\r\n".join(lines))
    stats = ScanStats()
    reference = list(iter_source_records(source, stats=stats))
    dest = tmp_path / "stage"
    actual = columnar.stage(source, dest)
    for key in ("lines_read", "records_parsed", "rows_too_large", "json_errors"):
        assert actual[key] == getattr(stats, key)
    assert actual["rows_too_large"] == 2
    assert actual["json_errors"] == 3
    table = pq.read_table(dest)
    assert table.column("line_number").to_pylist() == [2, 3, 9]
    assert table.column("id").to_pylist() == [r.get("id") for r in reference]


def test_empty_snapshot_is_queryable(tmp_path):
    dest = tmp_path / "stage"
    counts = columnar.stage(_source(tmp_path, "\n[]\n"), dest)
    assert counts["records_parsed"] == 0
    assert counts["json_errors"] == 1
    table = pq.read_table(dest)
    assert table.num_rows == 0
    assert table.schema == columnar.SCHEMA


@pytest.mark.parametrize("existing", ["empty_dir", "file", "full_dir"])
def test_existing_destination_is_untouched(tmp_path, existing):
    dest = tmp_path / "stage"
    if existing == "file":
        dest.write_text("keep")
    else:
        dest.mkdir()
        if existing == "full_dir":
            (dest / "marker").write_text("keep")
    with pytest.raises(FileExistsError):
        columnar.stage(_source(tmp_path, "{}"), dest)
    if existing == "file":
        assert dest.read_text() == "keep"
    elif existing == "full_dir":
        assert (dest / "marker").read_text() == "keep"
    else:
        assert list(dest.iterdir()) == []


@pytest.mark.parametrize("corruption", ["truncated", "crc", "not_gzip"])
def test_corrupt_input_never_publishes_partial_output(
    tmp_path, corruption, monkeypatch
):
    monkeypatch.setattr(columnar, "ROWS_PER_GROUP", 1)
    monkeypatch.setattr(columnar, "GROUPS_PER_FILE", 1)
    source = _source(tmp_path, ('{"id":"' + "x" * 1024 + '"}\n') * 16)
    raw = bytearray(source.read_bytes())
    if corruption == "truncated":
        del raw[-7:]
    elif corruption == "crc":
        raw[-8] ^= 1
    else:
        raw = b"invalid gzip stream"
    source.write_bytes(raw)
    with pytest.raises(SourceCorruptError):
        columnar.stage(source, tmp_path / "stage")
    assert list(tmp_path.iterdir()) == [source]


def test_output_failure_cleans_staged_parts(tmp_path, monkeypatch):
    source = _source(tmp_path, "{}\n{}\n")
    monkeypatch.setattr(columnar, "ROWS_PER_GROUP", 1)
    monkeypatch.setattr(columnar, "GROUPS_PER_FILE", 1)
    original = pq.ParquetWriter

    def fail_second_part(path, *args, **kwargs):
        assert not (tmp_path / "stage").exists()
        if path.name == "part-00001.parquet":
            raise OSError("disk full")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(pq, "ParquetWriter", fail_second_part)
    with pytest.raises(OSError, match="disk full"):
        columnar.stage(source, tmp_path / "stage")
    assert list(tmp_path.iterdir()) == [source]
