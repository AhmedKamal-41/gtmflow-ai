"""Full-corpus market coverage. Kept separate from the sampled lead importer."""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter, defaultdict
from pathlib import Path
from threading import Event, Thread

from app.pdl.config import COUNTRY_ALIAS_MAP, MAPPING_VERSION
from app.pdl.identity import compute_identity
from app.pdl.normalize import _clean_str, normalize_record
from app.pdl.source_reader import ScanStats, iter_source_records


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def summarize(buckets) -> dict:
    # Each bucket covers a segment, region and first byte of the identity hash.
    # Compare membership, including null regions, without exposing IDs in reports.
    grouped = Counter()
    totals = Counter()
    checksum = hashlib.sha256()
    for segment, region, prefix, count, fingerprint in sorted(buckets):
        checksum.update(
            json.dumps([segment, region, prefix, count, fingerprint]).encode()
        )
        totals[segment] += count
        grouped[segment, region] += count
    if not totals:
        raise ValueError("No eligible companies in snapshot")
    return {
        "segments": dict(totals),
        "unique_companies": sum(totals.values()),
        "membership_sha256": checksum.hexdigest(),
        "coverage": [
            {"segment": s, "region": r or None, "companies": n}
            for (s, r), n in sorted(grouped.items())
        ],
    }


def python_report(source: Path) -> dict:
    stats = ScanStats()
    seen = set()
    grouped = defaultdict(list)
    for raw in iter_source_records(source, stats=stats, max_error_examples=0):
        # Avoid running the entire lead normalizer for unrelated countries.
        country = (_clean_str(raw.get("country")) or "").lower()
        if COUNTRY_ALIAS_MAP.get(country) != "united states":
            continue
        company = normalize_record(raw)
        if not company.is_eligible:
            continue
        key = compute_identity(company).key
        if key in seen:
            continue
        seen.add(key)
        fingerprint = hashlib.sha256(key.encode()).hexdigest()
        grouped[
            company.candidate_segment, (company.region or "").lower(), fingerprint[:2]
        ].append(fingerprint)
    if not stats.reached_eof:
        raise ValueError("Incomplete source scan")
    result = summarize(
        (
            *group,
            len(items),
            hashlib.sha256("".join(sorted(items)).encode()).hexdigest(),
        )
        for group, items in grouped.items()
    )
    return {
        "records_parsed": stats.records_parsed,
        "lines_read": stats.lines_read,
        "json_errors": stats.json_errors,
        "rows_too_large": stats.rows_too_large,
        **result,
    }


def measure(fn) -> dict:
    """Wall time plus approximate peak RSS across the Python and local Java processes."""
    import psutil

    parent = psutil.Process()
    stop = Event()
    peak = 0

    def monitor():
        nonlocal peak
        while True:
            rss = 0
            for proc in [parent, *parent.children(recursive=True)]:
                try:
                    rss += proc.memory_info().rss
                except psutil.NoSuchProcess:
                    continue
            peak = max(peak, rss)
            if stop.wait(0.1):
                break

    thread = Thread(target=monitor, daemon=True)
    thread.start()
    start = time.perf_counter()
    try:
        data = fn()
        elapsed = time.perf_counter() - start
    finally:
        stop.set()
        thread.join()
    rate = data["records_parsed"] / elapsed
    return {
        "elapsed_seconds": round(elapsed, 3 if elapsed >= 1 else 6),
        "rows_per_second": round(rate, 3) if rate < 1 else round(rate),
        "peak_rss_bytes": peak,
        "mapping_version": MAPPING_VERSION,
        **data,
    }


def baseline(source: Path, work: Path) -> None:
    before = source.stat()
    report = measure(lambda: python_report(source))
    report.update(source_sha256=digest(source), source_bytes=before.st_size)
    if source.stat().st_mtime_ns != before.st_mtime_ns:
        raise ValueError("Source changed during the Python scan")
    write_json(work / "python.json", report)


def prepare(source: Path, work: Path) -> None:
    from app.pdl.columnar import stage

    path = work / "companies"
    before = source.stat()
    report = measure(lambda: stage(source, path))
    report.update(source_sha256=digest(source), source_bytes=before.st_size)
    if source.stat().st_mtime_ns != before.st_mtime_ns or not report["records_parsed"]:
        raise ValueError("Source changed during conversion or contained no records")
    write_json(work / "stage.json", report)


def spark_report(spark, directory: Path) -> dict:
    """Run the same first-eligible identity rule in Spark SQL without Python UDFs."""
    from pyspark.sql import functions as f

    from app.pdl.config import INDUSTRY_ALIAS_MAP

    def clean(name: str):
        return f.trim(f.regexp_replace(f.col(name), r"(?U)[\s\x1c-\x1f]+", " "))

    def normalized(name: str):
        return f.lower(f.coalesce(clean(name), f.lit("")))

    def lookup(mapping, field):
        entries = [f.lit(value) for pair in mapping.items() for value in pair]
        return f.element_at(f.create_map(*entries), normalized(field))

    raw = spark.read.parquet(str(directory.resolve()))
    count = raw.count()
    candidates = raw.withColumn(
        "segment", lookup(INDUSTRY_ALIAS_MAP, "industry")
    ).where(
        (lookup(COUNTRY_ALIAS_MAP, "country") == "united states")
        & f.col("segment").isNotNull()
        & (clean("name") != "")
    )
    fallback = f.concat_ws(
        "|", *(normalized(k) for k in ("name", "locality", "region", "country"))
    )
    identity = f.when(clean("id") != "", f.concat(f.lit("id:"), f.col("id"))).otherwise(
        f.concat(f.lit("fp:"), f.substring(f.sha2(fallback, 256), 1, 32))
    )
    # A shuffle can change row order. Keep the earliest eligible occurrence globally.
    winners = (
        candidates.groupBy(identity.alias("identity"))
        .agg(
            f.min_by(
                f.struct("segment", normalized("region").alias("region")), "line_number"
            ).alias("first_row")
        )
        .select("first_row.*", f.sha2("identity", 256).alias("member"))
    )
    buckets = winners.groupBy(
        "segment", "region", f.substring("member", 1, 2).alias("prefix")
    ).agg(
        f.count("*").alias("companies"),
        f.sha2(f.concat_ws("", f.sort_array(f.collect_list("member"))), 256).alias(
            "fingerprint"
        ),
    )
    return {"records_parsed": count, **summarize(buckets.toLocalIterator())}


def run_spark(work: Path, run: int) -> None:
    from pyspark.sql import SparkSession

    stage_info = json.loads((work / "stage.json").read_text())
    directory = work / "companies"
    parts = list(directory.glob("*.parquet"))
    if (
        len(parts) != stage_info["files"]
        or sum(p.stat().st_size for p in parts) != stage_info["parquet_bytes"]
    ):
        raise ValueError("Incomplete Parquet snapshot")

    def execute():
        spark = (
            SparkSession.builder.master("local[4]")
            .appName("GTMFlow market coverage")
            .config("spark.ui.enabled", "false")
            .config("spark.sql.shuffle.partitions", "32")
            .config("spark.ui.showConsoleProgress", "false")
            .getOrCreate()
        )
        try:
            spark.sparkContext.setLogLevel("WARN")
            return spark_report(spark, directory)
        finally:
            spark.stop()

    report = measure(execute)
    if report["records_parsed"] != stage_info["records_parsed"]:
        raise ValueError("Spark row count differs from staging")
    report.update(source_sha256=stage_info["source_sha256"])
    write_json(work / f"spark-{run}.json", report)


def validate(work: Path, repeats: int) -> dict:
    """Fail closed if the input, selected identities or groups differ."""
    from statistics import median

    def read(name):
        return json.loads((work / f"{name}.json").read_text(encoding="utf-8"))

    reference, staged = read("python"), read("stage")
    sparks = [read(f"spark-{i}") for i in range(1, repeats + 1)]
    for key in (
        "records_parsed",
        "lines_read",
        "json_errors",
        "rows_too_large",
        "mapping_version",
        "source_bytes",
        "source_sha256",
    ):
        if staged[key] != reference[key]:
            raise ValueError(f"Python/staging mismatch: {key}")
    for i, result in enumerate(sparks, start=1):
        for key in (
            "records_parsed",
            "mapping_version",
            "source_sha256",
            "segments",
            "unique_companies",
            "membership_sha256",
            "coverage",
        ):
            if result[key] != reference[key]:
                raise ValueError(f"Python/Spark run {i} mismatch: {key}")

    def timings(report):
        return {
            key: report[key]
            for key in ("elapsed_seconds", "rows_per_second", "peak_rss_bytes")
        }

    return {
        "snapshot": staged,
        "verified": {
            k: reference[k]
            for k in ("segments", "unique_companies", "membership_sha256")
        },
        "region_segment_groups": len(reference["coverage"]),
        "python_gzip": timings(reference),
        "spark_local_4_parquet": [timings(report) for report in sparks],
        "median_spark_seconds": median(report["elapsed_seconds"] for report in sparks),
    }


def main():
    import argparse
    import subprocess
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("python", "stage", "spark", "verify", "benchmark")
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(".cache/pdl_source/free_company_dataset.json.gz"),
    )
    parser.add_argument("--work", type=Path, default=Path(".cache/market"))
    parser.add_argument("--run", type=int, default=1, help="Spark report number")
    parser.add_argument(
        "--repeats",
        type=int,
        default=3,
        help="Number of Spark sessions to run or verify",
    )
    args = parser.parse_args()
    if min(args.run, args.repeats) < 1:
        parser.error("Run numbers and repeats must be positive")
    work = args.work
    work.mkdir(parents=True, exist_ok=True)
    if args.action == "benchmark":
        if any(work.iterdir()):
            parser.error("Use a new or empty work directory for each benchmark")

        # Fresh process per stage so prior memory and a warmed JVM cannot leak into timings.
        def invoke(step, *opts):
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "app.pdl.analytics",
                    step,
                    "--work",
                    str(work),
                    "--source",
                    str(args.source),
                    *opts,
                ],
                check=True,
            )

        invoke("python")
        invoke("stage")
        for run in range(1, args.repeats + 1):
            invoke("spark", "--run", str(run))
    if args.action == "python":
        baseline(args.source, work)
    elif args.action == "stage":
        prepare(args.source, work)
    elif args.action == "spark":
        run_spark(work, args.run)
    else:
        report = validate(work, args.repeats)
        write_json(work / "verified.json", report)
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
