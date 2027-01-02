# GTMFlow AI, Backend

FastAPI + Python service for the GTMFlow AI platform.

## Lead-selection assistant

`GET /api/assistant/status` reports the mode and whether the signed-in user can run it.
`POST /api/assistant/plan` accepts `{batch_id, request, max_leads}` (1–5 leads) and returns
company facts, unknowns, matched filters, eligible and matched counts and a tool trace. Unsupported or conflicting choices return `clarification_required`. The assistant handles up to 5,000 eligible leads from one complete import. It writes an actor-stamped audit event, not drafts.
After the user confirms the shortlist, `POST /api/batches/{id}/jobs` with
`{"job_type":"assistant_outreach","params":{"lead_ids":["<lead UUID>"]}}` queues only those
leads through the existing grounded-generation worker. Approval and delivery remain separate.

`AGENT_PROVIDER=mock` is the default, a fixed demonstration without model calls. Real planning
requires `USE_MOCK_AI=false`, `AGENT_PROVIDER=openai` and `OPENAI_API_KEY`; `AGENT_MODEL` defaults
to `gpt-4o-mini`. `AI_PROVIDER` still selects the drafting model. Guests cannot run a paid planner.

LangGraph keeps track of the current search, the inspected lead IDs, and the remaining model
turns. LangChain binds the planner's tools for each turn and passes the tool results back to
OpenAI. A search with zero matches can end with an empty shortlist. For a nonempty proposal,
the server checks each selected ID against the leads inspected in that import. Each request
gets up to six planner calls. Install the locked dependencies using the setup command below.

## Prerequisites

- Python 3.12 (verified runtime)
- PostgreSQL 15+ (the test suite uses in-memory SQLite, no Postgres needed for `pytest`)
- Docker (optional, only for the one-liner local Postgres below)

## Setup

For a fresh isolated mock demo, use the [local setup](../README.md#local-setup). Those commands select mock integrations in both API and worker without changing an existing environment file. The commands below describe the general backend setup; inspect configuration before starting a working database.

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate          # macOS / Linux
# .venv\Scripts\activate           # Windows PowerShell
pip install --require-hashes -r requirements-lock.txt
test -f .env || cp .env.example .env
```

## Local Postgres (optional, via Docker)

```bash
docker run --name gtmflow-postgres \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=gtmflow \
  -p 127.0.0.1:5432:5432 -d postgres:16
```

Then point `.env` at it:

```
DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/gtmflow
```

## Database initialization

Tables are not auto-created on startup (schema changes should be deliberate). As of Phase 2 this is Alembic-managed:

```bash
# Fresh database (nothing in it yet)
alembic upgrade head

# An existing database that was created by the OLD `init_db.py` /
# `create_all` path (anything deployed before Phase 2) -- adopt it first,
# never run `alembic stamp head` directly:
python scripts/verify_baseline_schema.py --stamp
alembic upgrade head
```

`verify_baseline_schema.py` checks the target database's actual schema against what `0001_baseline` expects before stamping anything, and refuses (with a clear diff) if it doesn't match. See that script's docstring and `docs/engineering-log/decisions.md` for the full rationale.

Migrations are never run automatically by the app process (see `app/main.py`, which wires routes, access control and HTTP protections) -- always an explicit command, never something a web worker triggers on boot.

`python -m app.core.init_db` still exists for quick local/throwaway bring-up without Alembic (e.g. a scratch SQLite file), but is not the path for anything you intend to keep or deploy.

## Operator accounts

Each account has a private workspace. Health, authentication options and account entry points are public. Sessions protect the application, including API documentation. Operators can change their own data, viewers can read their own records and guests get a temporary sample workspace with a limited set of actions. Guest models and delivery stay local.

See [SMTP and recovery settings](../docs/integrations.md#account-mail) for verified accounts. Local codes require explicit test mode. Refer to [workspace migration](../docs/workspace-migration.md) before upgrading a shared database.

Operator accounts are made with the CLI (the password is prompted twice and never echoed; for scripted
setup it can come from `GTMFLOW_NEW_PASSWORD`):

```bash
python -m app.auth_cli create-user admin                  # role: operator (all actions)
python -m app.auth_cli create-user auditor --role viewer  # read-only
python -m app.auth_cli set-password admin                 # revokes admin's sessions
python -m app.auth_cli disable auditor                    # revokes their sessions
python -m app.auth_cli revoke-sessions admin
python -m app.auth_cli list
```

- **Sign-in:** `POST /api/auth/login {username, password}` sets the
  `gtmflow_session` cookie (HttpOnly, SameSite=Lax, Secure by default) and
  returns a `csrf_token`.
- **CSRF:** send that token as `X-CSRF-Token` on every POST, PUT, PATCH and
  DELETE. `GET /api/auth/session` returns it again for a live session.
  `POST /api/auth/logout` revokes the session.
- **Limits:** passwords need 12–256 characters; scrypt defaults to N=32768, r=8, p=3.
  Five consecutive failures lock the account for 15 minutes, including under
  parallel requests. A shared peer limit allows 30 attempts per five minutes. Sessions expire after
  `SESSION_IDLE_MINUTES` of inactivity or `SESSION_ABSOLUTE_HOURS` in total.
- **Recorded actors:** reviews, revisions, seller activations and delivery
  resolutions record `user:<name>`; background work records
  `job:user:<name>`; every audit event carries `actor`, and user/job events carry a stable `actor_user_id`. Security changes and login/logout are audited too. Rows from before
  Phase 12 keep their original `local-demo-unauthenticated` label.

Login requires JSON and, for browser requests, an allowed Origin. Login bodies
are bounded and passwords are never reflected in validation errors. With curl,
keep a private cookie jar, avoid putting a real password into shell history,
and pass the returned CSRF token:

```bash
umask 077
curl -c jar -H 'Content-Type: application/json' -d '{"username":"admin","password":"…"}' \
  http://localhost:8000/api/auth/login                   # note csrf_token in the response
curl -b jar -H "X-CSRF-Token: $TOKEN" -X POST http://localhost:8000/api/demo/run
```

(Tested with curl 8.5.0: it sends the `Secure` cookie to `localhost` and
`127.0.0.1` over plain http. For any other plain-http host, set
`SESSION_COOKIE_SECURE=false` for local testing only.)

## Run the API

```bash
SESSION_COOKIE_SECURE=false uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

Health endpoints:

- http://localhost:8000/api/health
- http://localhost:8000/health (alias)

Both return:

```json
{ "status": "ok", "service": "gtmflow-ai-backend", "version": "0.1.0" }
```

## Background jobs

Long batch operations can run as durable background jobs instead of inside
the request. Queue them with `POST /api/batches/{batch_id}/jobs` (or the
"Background jobs" panel on the batch page), then run at least one worker:

```bash
python -m app.jobs.worker            # runs until SIGINT/SIGTERM
python -m app.jobs.worker --drain    # processes every claimable job, then exits
```

Queue ranking with `fit_score`, or generation with `generate_summary` and `generate_outreach`. The `assistant_outreach` and `selected_outreach` handlers require `params.lead_ids` in one import, up to 5 and 25 IDs respectively. Selected outreach checks current ranking. Outreach defaults to skipping existing drafts. Pass `params.regenerate=true` to regenerate existing drafts only. `GET /api/batches/{id}/eligibility` returns counts. Repeat `lead_id` up to 25 times for selected IDs. For assistant picks include `job_type=assistant_outreach`. `push_hot` cannot confirm real Slack posts.

- **Progress:** `GET /api/jobs/{id}` (counts, `progress_pct`); items with
  `GET /api/jobs/{id}/items`; list with `GET /api/jobs?batch_id=`.
- **Cancel:** `POST /api/jobs/{id}/cancel`.
- **Duplicates:** an identical job already queued or running is returned
  instead of queued twice.
- **Worker shutdown:** a stopped worker hands its job back at once. A killed
  worker's job is taken over after its lease (60 s) expires.
- **Retries:** transient provider errors are retried for up to 3 attempts per item.
  Selected and assistant draft items have one worker-level attempt, and Slack deliveries are never retried automatically.

The worker uses the same `.env` as the API. **If `.env` has
`USE_MOCK_AI=false`, the worker makes real (possibly paid) model calls.**

## Imports

`POST /api/batches/preview` accepts a multipart CSV file with an optional JSON `mapping` string from source headers to canonical fields. A blank target ignores a column. The response includes suggested mappings, five sample rows, counts and validation errors. Correct duplicate headers, invalid email addresses and row lengths. The upload needs at least one valid lead with `company_name`.

Use the same file and mapping at `POST /api/batches/upload`. Choose `duplicate_policy=skip` or `merge`. Merging fills blanks on the existing record and retains its original import. A matching opt-out applies even when a duplicate is skipped. Omitting the policy preserves the original separate-import behavior. Counts distinguish inserted, merged, skipped and invalid rows. Preview includes all row errors, upload includes up to 50 examples.

Writes commit in chunks of 500 valid rows. For a partial or interrupted upload, supply `resume_batch_id` for that import with identical file bytes, mapping and policy. The cursor counts processed duplicates too. Older uploads require the original automatic mapping. An ordinary upload without the ID starts a new import.

## Slack delivery

See the [preview and delivery protocol](../docs/integrations.md#slack-incoming-webhook). Real handoffs require a current single-lead preview. Force cannot override approval, confirmed delivery or contact holds.

## AI providers

`USE_MOCK_AI=true` (default) uses the deterministic mock. With
`USE_MOCK_AI=false`, `AI_PROVIDER` selects:

- `openai` (default): requires `OPENAI_API_KEY`.
- `qwen3-4b-lora-v1`: requires `LORA_INFERENCE_BASE_URL`, pointing to an
  OpenAI-compatible server that serves the Phase 8 adapter under that name.

Generated drafts carry runtime quality flags (`runtime-checks-v1`).
Approving a flagged outreach draft requires `acknowledged_quality_flags`
listing exactly the flags shown.

## Run tests

```bash
unset TEST_DATABASE_URL
python -m pytest -q
```

Without `TEST_DATABASE_URL` the suite uses in-memory SQLite and skips PostgreSQL-specific checks. Follow the [isolated runbook](../docs/deployment.md#isolated-verification) for the separate PostgreSQL run.

## API endpoints

### Health

| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | Standard health payload |
| GET | `/health` | Alias |

### Batches & leads

| Method | Path | Notes |
|---|---|---|
| POST | `/api/batches/upload` | multipart (`file`, optional `batch_name`); 201 with `BatchUploadResponse` (per-row errors included) |
| GET | `/api/batches` | List batches, newest first |
| GET | `/api/batches/{batch_id}` | Batch detail with counts |
| GET | `/api/leads?batch_id=…` | All leads, optionally filtered by batch |
| GET | `/api/leads/{lead_id}` | One lead |

### Ranking and inbox

Use `POST /api/leads/{id}/fit-score` or `POST /api/batches/{id}/fit-score` with an active target profile. `GET /api/inbox` supports `stage`, `priority`, `q`, `batch_id`, `actionable`, `limit` and `offset`. The total reflects the filters. Counts remain workspace-wide.

### AI generation

| Method | Path | Notes |
|---|---|---|
| POST | `/api/leads/{lead_id}/generate-summary` | Persists `AIOutput(output_type="company_summary")`; local templates by default |
| POST | `/api/leads/{lead_id}/generate-outreach` | Persists `AIOutput(output_type="outreach_email")`; requires an active seller and eligible contact |
| GET | `/api/leads/{lead_id}/ai-outputs` | All outputs for one lead, newest first |
| GET | `/api/leads/{lead_id}/latest-ai-output?output_type=…` | 404 if no output of that type |

### Slack push

Preview with `GET /api/leads/{id}/push-preview`. Confirm with `POST /api/leads/{id}/push` and the exact preview hash. Inspect `GET /api/leads/{id}/pushes` for recorded attempts.

### Outreach review

| Method | Path | Notes |
|---|---|---|
| POST | `/api/leads/{lead_id}/approve-outreach` | Supply `ai_output_id`, `content_hash` and all required `acknowledged_quality_flags` codes. 404 if unknown, 400 if the output belongs to a different lead or isn't outreach, 409 if a newer outreach draft now exists for this lead (stale draft). Idempotent: an identical repeat returns the existing review, `idempotent_replay: true`. |
| POST | `/api/leads/{lead_id}/reject-outreach` | Supply `ai_output_id`, `content_hash` and a nonempty `reason`. |

### Metrics

| Method | Path | Notes |
|---|---|---|
| GET | `/api/metrics/dashboard` | [Current lead stages, recorded outcomes, draft history and delivery measures](../docs/metrics.md). |

## Sample local API calls

Use the private cookie jar and CSRF token obtained during sign-in. Replace the sample file and mapping as needed.

```bash
curl -b jar -H "X-CSRF-Token: $TOKEN" -F 'file=@../sample_data/leads_sample.csv' http://localhost:8000/api/batches/preview
curl -b jar -H "X-CSRF-Token: $TOKEN" -F 'file=@../sample_data/leads_sample.csv' -F duplicate_policy=skip http://localhost:8000/api/batches/upload
curl -b jar 'http://localhost:8000/api/inbox?actionable=true&limit=10'
```

## Test notes

- **Fixtures:** `client` is signed in as an operator and sends the CSRF header. `anon_client` is anonymous, and `app_client()` builds more clients (for example a viewer). All of them override `get_session` with the test database.
- **Setup and isolation:** `tests/conftest.py` forces mock AI, empty keys, mock Slack, non-Secure cookies (the test client uses plain http) and cheap password hashing. It blocks every non-loopback network connection.
- **Access control:** `test_phase12_auth.py` walks every route in the app's OpenAPI schema and asserts that anonymous requests are refused.
- **Postgres-only tests** (concurrency, process kill, takeover) skip unless `TEST_DATABASE_URL` points at a **disposable** PostgreSQL. Every table is dropped around each test.

## Layout

```
app/
├── api/            # routers (thin): auth (login + app-wide access check), batches, leads, scoring,
│                   # fit_scoring, ai, outreach_review, push, jobs, metrics, seller_profile, annotation, demo
├── core/           # config, database, actor (who is acting), hashing
├── models/         # SQLAlchemy models (incl. users/sessions, background jobs, delivery ledger)
├── schemas/        # Pydantic request/response models
├── services/       # DB writes + WorkflowEvents: generation, draft review, delivery, metrics, auth, ...
├── jobs/           # durable background jobs: queue, handlers, runner, worker CLI
├── ai/             # AIClient ABC, mock/OpenAI/LoRA clients, grounding, prompts, runtime quality checks
├── scoring/        # legacy 100-point scorer and versioned company-fit scorer (pure)
├── evaluation/     # frozen Phase 7/9 evaluation criteria and metrics
├── datasets/, pdl/ # dataset building and the PDL importer
├── integrations/   # Slack payload builder + sender
└── auth_cli.py     # operator account CLI
alembic/versions/   # 13 migrations (0001 … 0013_auth_hardening)
tests/              # pytest suite
```

## Release verification

Follow the [isolated test runbook](../docs/deployment.md#isolated-verification). The PostgreSQL test suite drops tables. Use a new, disposable database and a second empty database for the release harness.
