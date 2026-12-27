"""Offline tests for full-snapshot coverage and identity reconciliation."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from app.pdl import analytics as job


def fixture_source(tmp_path: Path) -> Path:
    base = {
        "country": " united\tStates ",
        "industry": "Medical PRactice",
        "name": "ACME",
        "region": "New York",
        "locality": "Queens",
    }
    rows = [
        dict(base, id="a", country="usa"),
        dict(base, id="a"),
        dict(base, id="a", industry="real estate", region="Wyoming"),
        dict(base, id=" ", region=None),
        dict(base, name=" acme ", region=" "),
        dict(base, id=21, industry="real\u00a0 Estate", region=" Ohio "),
        dict(base, id="c", industry="Hospital & Health Care"),
        dict(base, id="d", industry="hospitality"),
        dict(base, id="e", name="\t"),
        dict(base, id="f", country="United States Minor Outlying Islands"),
    ]
    path = tmp_path / "fixture.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
        f.write("bad json\n")
    return path


def test_reference_grouping(tmp_path):
    result = job.python_report(fixture_source(tmp_path))
    assert result["records_parsed"] == 10 and result["json_errors"] == 1
    assert result["segments"] == {"healthcare": 3, "real_estate": 1}
    assert result["coverage"] == [
        {"segment": "healthcare", "region": None, "companies": 1},
        {"segment": "healthcare", "region": "new york", "companies": 2},
        {"segment": "real_estate", "region": "ohio", "companies": 1},
    ]


def test_spark_reconciles_cross_file_duplicates(tmp_path, monkeypatch):
    for pkg in ("pyspark", "pyarrow", "isal", "orjson", "psutil"):
        pytest.importorskip(pkg)
    from app.pdl import columnar

    monkeypatch.setattr(columnar, "ROWS_PER_GROUP", 2)
    monkeypatch.setattr(columnar, "GROUPS_PER_FILE", 1)
    source = fixture_source(tmp_path)
    job.baseline(source, tmp_path)
    job.prepare(source, tmp_path)
    job.run_spark(tmp_path, 1)
    assert job.validate(tmp_path, 1)["verified"]["unique_companies"] == 4
    path = tmp_path / "spark-1.json"
    data = json.loads(path.read_text())
    data["membership_sha256"] = "different identities"
    job.write_json(path, data)
    with pytest.raises(ValueError, match="membership_sha256"):
        job.validate(tmp_path, 1)


def test_reject_incomplete_snapshot(tmp_path):
    pytest.importorskip("pyspark")
    job.write_json(tmp_path / "stage.json", {"files": 2, "parquet_bytes": 400})
    with pytest.raises(ValueError, match="Incomplete Parquet"):
        job.run_spark(tmp_path, 1)


def test_different_input_hash_rejected(tmp_path):
    common = dict.fromkeys(
        (
            "records_parsed",
            "lines_read",
            "json_errors",
            "rows_too_large",
            "mapping_version",
            "source_bytes",
        ),
        1,
    )
    for name in ("python", "stage", "spark-1"):
        job.write_json(tmp_path / f"{name}.json", dict(common, source_sha256=name))
    with pytest.raises(ValueError, match="source_sha256"):
        job.validate(tmp_path, 1)
