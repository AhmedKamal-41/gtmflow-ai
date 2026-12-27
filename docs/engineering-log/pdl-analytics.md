# Market coverage with PySpark and Parquet

How many US companies in the source file qualify for GTMFlow's healthcare and real estate segments, and where are they located? This offline workflow answers that question across the entire snapshot. The application continues to sample 2,500 leads per segment through its existing importer. This job never inserts leads, calls an AI service or sends outreach.

## Results

On December 26, 2026 the Python reference and three separate local Spark runs agreed on **961,885 unique eligible companies** out of **32,330,231 records**. Healthcare accounted for 696,880 and real estate for 265,005. All 104 segment and region groups matched, including groups without a reported region. The identity checksums matched as well. No records were oversized or malformed.

[Recorded timings, file sizes and checksums](pdl-analytics-benchmark.json)

| Operation | Wall time | Input rows per second | Sampled peak RSS |
| --- | ---: | ---: | ---: |
| Python reference, gzip JSONL | 340.686 s | 94,898 | 246.1 MiB |
| One-time Parquet staging | 177.981 s | 181,650 | 146.1 MiB |
| PySpark on Parquet, run 1 | 30.145 s | 1,072,496 | 1,601.4 MiB |
| PySpark on Parquet, run 2 | 29.653 s | 1,090,284 | 1,801.8 MiB |
| PySpark on Parquet, run 3 | 27.440 s | 1,178,211 | 1,563.7 MiB |

The median Spark analysis took **29.653 seconds** after staging. Adding conversion to that median gives **207.634 seconds** of processing for a new snapshot. The Python reference reads compressed JSON and uses the existing lead normalizer. Spark uses four local threads and a smaller columnar projection. The timing difference includes format, parsing, parallelism and implementation changes. Spark used more memory.

These measurements came from one shared Linux environment running Python 3.12.16, Java 21 and PySpark 4.0.1. The independent Python scan ran alongside staging and the Spark jobs. Each Spark session started in a new process and included JVM startup, a row count, grouping, membership checks and shutdown. Download, input file hashing and report writes are outside the timers. The process tree was sampled every 100 ms, including the JVM. Summing resident memory can double-count shared pages. The benchmark command below runs the stages sequentially for easier reproduction. Times depend on available resources and filesystem caching.

## How selection works

1. [Stage the source](../../backend/app/pdl/columnar.py). Stream the single gzip file into bounded Arrow batches. Retain the physical line number and six fields for identity, eligibility and location. Publish the directory only after a complete scan. The 2,378,824,357-byte source yielded 72 Zstandard Parquet files totaling 1,402,867,661 bytes. This is a projection that drops unused fields.
2. [Build the coverage report](../../backend/app/pdl/analytics.py). Apply the [country and industry rules](../../backend/app/pdl/config.py) with Spark SQL expressions. Require a company name. Use the source ID or the existing normalized name and location fingerprint. Select the earliest eligible row for each identity across all files, even when a later row belongs to a different segment.
3. Reconcile the output. The Python reference uses the existing streaming reader, normalizer and identity functions. Both paths sort identity hashes within segment, region and hash prefix, then hash the groups in a fixed order. A different company with the same group count will change the digest. Verification checks source hashes, parser counts, mapping version, region counts, segment counts and membership. Only aggregate results leave the job.

## Reproduce locally

Use Python 3.12 and Java 21 on Linux. Run from `backend/`. The analytics dependencies are optional and separate from the web service. Allow space for the gzip file, Parquet parts, Spark scratch files and the environment. Use a fresh work directory for each snapshot.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements-lock.txt
python -m pip install -r requirements-analytics.txt
export SPARK_LOCAL_IP=127.0.0.1
export PYSPARK_PYTHON="$PWD/.venv/bin/python"
export PYSPARK_SUBMIT_ARGS="--driver-memory 2g --conf spark.driver.extraJavaOptions=-XX:ActiveProcessorCount=4 pyspark-shell"

python -m pytest -q tests/test_columnar.py tests/test_pdl_analytics.py
python -m app.pdl.cli download
python -m app.pdl.analytics benchmark --work .cache/market --repeats 3
```

To use an existing gzip snapshot, skip the download and pass `--source /path/to/companies.json.gz` to the benchmark. The mirrored dataset can change. Match the SHA-256 in the results file before comparing exact counts. Each benchmark produces `python.json`, `stage.json`, `spark-1.json` through `spark-3.json` and, after validation, `verified.json`. Open a Spark report to see the regional breakdown. To rerun just the Spark analysis and verify all four results against the same reference, run the following.

```bash
python -m app.pdl.analytics spark --work .cache/market --run 4
python -m app.pdl.analytics verify --work .cache/market --repeats 4
```

The source is the [People Data Labs free company dataset](https://huggingface.co/datasets/andreaaltomani/company-dataset), mirrored by andreaaltomani under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Derived results filter, deduplicate and aggregate the company records. Keep the source and generated data in the ignored cache.
