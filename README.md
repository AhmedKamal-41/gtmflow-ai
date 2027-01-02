<div align="center">
  <img src="docs/assets/logo.svg" alt="GTMFlow" width="96" />
</div>

# GTMFlow AI

[Open the live demo](https://gtmflow-ai-production.up.railway.app) · [Try the walkthrough](docs/demo-script.md) · [Run locally](#local-setup) · [Deploy and verify](docs/deployment.md)

GTMFlow helps one person turn a list of companies into a reviewed outreach queue. Describe your target customers, see why each lead ranks where it does, edit a draft and approve the exact version you want to use. A Slack handoff shares an internal summary and a link to the lead. **GTMFlow does not email prospects.**

## Try it with sample data

Choose **Try the demo** on the sign-in page. Each guest gets a fresh workspace with ten fictional leads, a seller profile, two Hot matches and one draft awaiting review. Open the draft from **Today**, make an edit, approve the new version and preview a simulated Slack handoff. Use **Reset demo** to start over after pending jobs finish.

Guest workspaces expire. Guest planning and drafting run locally on the application server and Slack is simulated even when private accounts use external integrations. Guests cannot upload their own contact lists or replace the sample seller. Use fictional data for any free-text edits.

## Use a private workspace

1. Sign in or, where email registration is enabled, create and verify your account. Each account has its own workspace. Guest records stay in the demo.
2. Set up the seller profile and activate a revision with at least one target preference. The [ranking model](docs/scoring-model.md) compares industry, size, location, contact role and keywords. Hot means close fit to your stated targets. It says nothing about buying intent.
3. Add a lead manually or preview a UTF-8 CSV. Map the company column, review errors and choose how to handle duplicates. See [import and retry behavior](backend/README.md#imports).
4. Use **Leads** or **Today** to find records needing a score, draft or decision. Search includes company, contact and email. The assistant can shortlist matching leads from a single import.
5. Prepare drafts, check the supporting facts and review any quality flags. Editing or regenerating creates a new version. Changes to the seller or lead can invalidate a draft. Approve the current content before delivery.
6. Preview the exact Slack text, destination and mode. With a configured real destination, confirmation applies to that message and approval. Simulations remain separate in [Insights](docs/metrics.md). Manually record contact, replies and conversions to track outcomes.

## What is included

| Capability | Boundaries |
|---|---|
| Private accounts | One owner per workspace. Operator and read-only viewer roles. There is no shared-team invitation flow. |
| Imports | Up to 20 MiB and 50,000 nonblank data rows per file. A company name is required. Blank email is allowed. |
| Lead matching | Email first, otherwise company, website host and contact name. Merge fills missing data. Contact holds persist across reimports. |
| Assistant | Up to 5,000 eligible leads in one import and five suggestions per request. Unsupported filters prompt clarification. The user chooses whether to queue drafts. |
| Background work | Ranking, generation and simulated batch handoffs use a separate worker. Selected outreach accepts up to 25 leads per import. Skips and failures are reported separately. |
| Models | Deterministic templates by default. Private workflows can opt in to OpenAI or a separately hosted Qwen3-4B LoRA adapter. The assistant has a separate provider setting. [Model evidence](docs/ai-workflow.md) |
| Delivery | A real Slack destination belongs to one configured private workspace. Every real dispatch requires an individual preview confirmation. [Integration settings](docs/integrations.md) |

## Local setup

Use Python 3.12, Node.js 24 and PostgreSQL 16. The following commands assume a fresh checkout and a local Docker installation. Keep the database, API and worker on your own machine. No external model, SMTP server or Slack webhook is needed.

Run from the repository root in the first terminal. Wait for PostgreSQL readiness before running migrations.

```bash
docker run -d --name gtmflow-demo-pg -e POSTGRES_PASSWORD=local-demo-only \
  -e POSTGRES_DB=gtmflow_demo -p 127.0.0.1:55432:5432 postgres:16
until docker exec gtmflow-demo-pg pg_isready -U postgres -d gtmflow_demo; do sleep 1; done
cd backend
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements-lock.txt
export DATABASE_URL=postgresql+psycopg://postgres:local-demo-only@127.0.0.1:55432/gtmflow_demo
export USE_MOCK_AI=true AGENT_PROVIDER=mock OPENAI_API_KEY= SLACK_WEBHOOK_URL= SMTP_HOST=
export SESSION_COOKIE_SECURE=false ALLOWED_ORIGINS=http://localhost:3000
export GUEST_ACCESS_ENABLED=true SELF_SIGNUP_ENABLED=true ALLOW_TEST_EMAIL=true
.venv/bin/python -m alembic upgrade head
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

In a second terminal, start the worker against the same database.

```bash
cd backend
export DATABASE_URL=postgresql+psycopg://postgres:local-demo-only@127.0.0.1:55432/gtmflow_demo
export USE_MOCK_AI=true AGENT_PROVIDER=mock OPENAI_API_KEY= SLACK_WEBHOOK_URL= SMTP_HOST=
.venv/bin/python -m app.jobs.worker
```

In a third terminal, start the web app.

```bash
cd frontend
npm ci
API_PROXY_TARGET=http://127.0.0.1:8000 NEXT_PUBLIC_API_BASE_URL= npm run dev -- --hostname 127.0.0.1
```

Open [localhost:3000](http://localhost:3000). Local verification and reset codes appear in the API terminal only because this example explicitly combines test mail, empty SMTP settings and insecure localhost cookies. Keep those settings off public servers. For an account without test mail, run `.venv/bin/python -m app.auth_cli create-user admin` from the configured backend environment.

## Operations and project record

- [Deployment, migration and isolated verification](docs/deployment.md) covers release checks and recovery. Read the [workspace migration guide](docs/workspace-migration.md) before upgrading shared data.
- [Architecture](docs/architecture.md), [technical diagrams and training evidence](docs/technical-reference.md), [backend API](backend/README.md), [frontend](frontend/README.md), [environment example](backend/.env.example) and [dependency security](docs/dependency-security.md) describe the current code.
- [Project history](PROJECT.md) and the [engineering log](docs/engineering-log/README.md) preserve earlier experiments, training, evaluations and performance measurements. The optional [PySpark market analysis](docs/engineering-log/pdl-analytics.md) runs independently of the web app.
- [Release verification workflow](.github/workflows/release.yml) runs with isolated databases and mock integrations. The deployed version and enabled account options can differ from this checkout.

Built by [Ahmed Ali](https://github.com/AhmedKamal-41).
