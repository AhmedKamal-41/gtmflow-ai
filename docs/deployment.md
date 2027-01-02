# Release and operations guide

[Live demo](https://gtmflow-ai-production.up.railway.app) · [Local setup](../README.md#local-setup) · [Configuration](../backend/.env.example) · [Data migration](workspace-migration.md)

## Production topology

Use HTTPS at the web edge and keep PostgreSQL, the worker and preferably the API on a private network. Deploy one compatible application revision across the frontend, API and worker.

| Process | Working directory | Build or start command |
|---|---|---|
| API and worker dependencies | `backend/` | `python -m pip install --require-hashes -r requirements-lock.txt` with Python 3.12 |
| Schema migration, once per release | `backend/` | `python -m alembic upgrade head`, after rehearsal and backup |
| API | `backend/` | `uvicorn app.main:app --host 0.0.0.0 --port "$PORT"` |
| Worker | `backend/` | `python -m app.jobs.worker` |
| Web build | `frontend/` | `npm ci && npm run build` with Node 24 |
| Web process | `frontend/` | `npm run start -- --hostname 0.0.0.0 --port "$PORT"` |

Configure the same `DATABASE_URL` and model settings on the API and worker. Set `ALLOWED_ORIGINS` to exact comma-separated frontend origins, `SESSION_COOKIE_SECURE=true` and `ALLOW_TEST_EMAIL=false`. Configure the trusted proxy and request limits at the edge. The API health endpoint is `/api/health`. Its static response checks reachability only. Confirm database connectivity with an authenticated workspace read and exercise the worker with a synthetic job.

At frontend **build time**, leave `NEXT_PUBLIC_API_BASE_URL` empty and set `API_PROXY_TARGET` to the API origin reachable from the Next.js server. Rebuild when that target changes. Secrets belong in backend service settings. Keep a record of which commit and build each service runs.

## Accounts and optional services

- Enable `GUEST_ACCESS_ENABLED=true` for sample workspaces. `GUEST_SESSION_HOURS` defaults to 2. Expired guest data is cleaned up by the worker. Private sessions default to 60 idle minutes and 12 hours maximum.
- Enable `SELF_SIGNUP_ENABLED=true` with working mail for self-registration. `SELF_SIGNUP_ROLE` defaults to operator. Optional `SIGNUP_ALLOWED_EMAIL_DOMAINS` is a comma-separated allowlist. Without registration, provision users via the [account CLI](../backend/README.md#operator-accounts).
- Configure [account mail, models and Slack](integrations.md) individually. Test them with a controlled private account and approved destinations. Keep production credentials out of disposable checks.

## Isolated verification

Use a clean checkout. The PostgreSQL pytest fixture **drops tables** in `TEST_DATABASE_URL`. Use a new disposable server for the commands below. Keep the test and release databases separate from each other and from any application or backup. Ports 55433, 18000 and 13000 must be free.

```bash
set -eu
docker run -d --name gtmflow-release-pg -e POSTGRES_PASSWORD=isolated-test-only \
  -p 127.0.0.1:55433:5432 postgres:16
until docker exec gtmflow-release-pg pg_isready -U postgres; do sleep 1; done
docker exec gtmflow-release-pg createdb -U postgres gtmflow_phase12_test
docker exec gtmflow-release-pg createdb -U postgres gtmflow_phase12_release
export USE_MOCK_AI=true AGENT_PROVIDER=mock OPENAI_API_KEY= SLACK_WEBHOOK_URL=
export SMTP_HOST= LORA_INFERENCE_BASE_URL= LORA_INFERENCE_API_KEY=
export SESSION_COOKIE_SECURE=false ALLOW_TEST_EMAIL=true
export NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_API_BASE_URL= API_PROXY_TARGET=http://127.0.0.1:18000
unset TEST_DATABASE_URL DATABASE_URL
cd backend
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements-lock.txt
python -m pytest -q
TEST_DATABASE_URL=postgresql+psycopg://postgres:isolated-test-only@127.0.0.1:55433/gtmflow_phase12_test python -m pytest -q
cd ../frontend
npm ci
npm test
npm run typecheck
npm run build
cd ../backend
python scripts/verify_release.py --with-frontend \
  --database-url postgresql+psycopg://postgres:isolated-test-only@127.0.0.1:55433/gtmflow_phase12_release
```

The release harness accepts an empty loopback database named `gtmflow_phase12_*`. It starts the built frontend, API and worker with synthetic records and mock integrations. Without a database URL it uses temporary SQLite and skips PostgreSQL migration checks. Recreate the disposable environment before a new gate run. Remove the isolated test container and its anonymous volume after recording the results.

### Browser journeys

With the same terminal and disposable PostgreSQL server, keep port 18025 free for the local test inbox. The browser check launches the built frontend, API and worker. Each private test uses a different synthetic address. The local SMTP receiver accepts only that address. No real integrations are enabled.

```bash
docker exec gtmflow-release-pg createdb -U postgres gtmflow_phase12_browser
python -m pip install playwright==1.66.1 aiosmtpd==1.4.6
python -m playwright install chromium
python scripts/verify_release.py --browser-only \
  --database-url postgresql+psycopg://postgres:isolated-test-only@127.0.0.1:55433/gtmflow_phase12_browser
```

The checks cover keyboard navigation, retry and expired sessions, guest approval, copy, export, simulated handoffs, reminder tracking, signup and recovery, imports, filters, conflicts between tabs and assistant jobs. The review link test checks the generated HTTPS path, then replays that path against loopback in a fresh mobile session. Run a separate smoke test with the deployed public origin before real delivery.

## Cutover and recovery

1. Rehearse migrations on an isolated restored copy. Follow the [private workspace migration procedure](workspace-migration.md) for archived data, backup comparisons and rollback limits.
2. Drain or explicitly cancel queued work. Stop traffic and workers before migrating. Record unresolved deliveries. Upgrade once, then check `python -m alembic current` and `python -m alembic check`.
3. Start the new API, worker and web build. Confirm two accounts cannot see each other's leads. In a guest workspace check review, simulated delivery and reset. Verify registration, password recovery and real integration settings only where enabled. Record any untested paths.
4. Monitor API failures, queue age, offline providers, email failures and unknown delivery outcomes. If a rollout fails after private writes, preserve the database and repair forward. Reconcile every uncertain handoff before attempting delivery again.

| Symptom | Recovery |
|---|---|
| Session expired during an import | Sign back into the same account. Use the original CSV, column mapping, duplicate policy and explicit resume ID. |
| Worker logs `waiting_for_schema` | The database is unavailable or behind this build. The worker checks for committed migrations every two seconds for up to two minutes before any cleanup or job claim. If it exits with `schema_wait_timeout`, check the API migration, database access and release version before restarting. |
| Job stays queued | Check the worker and its database settings. Queuing a second job will not repair a disconnected worker. |
| Worker stopped mid-job | Restart a compatible worker. A hard stop leaves a lease for 60 seconds by default. Completed items stay committed. Inspect failed and skipped items separately. |
| Model request timed out | Inspect provider status and item outcomes before retrying. A provider may have billed the original request. Generation never grants approval. |
| Slack outcome unknown | Check the actual channel. Record the finding in the delivery history. Changing the draft does not clear an unresolved attempt. |
