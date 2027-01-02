# 🎯 GTMFlow AI

<div align="center">

**AI-powered lead prioritization and outreach — from a CSV to an approved email draft**

[![Next.js](https://img.shields.io/badge/Next.js-15-black?logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind-3-38B2AC?logo=tailwindcss&logoColor=white)](https://tailwindcss.com/)

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![LangGraph](https://img.shields.io/badge/LangGraph-Assistant-1C3C3C?logo=langgraph&logoColor=white)](https://github.com/langchain-ai/langgraph)
[![OpenAI](https://img.shields.io/badge/OpenAI-GPT--4o%20mini-412991?logo=openai&logoColor=white)](https://openai.com/)

**[🚀 Live Demo](https://gtmflow-ai-production.up.railway.app) · [📸 Screenshots](#screenshots) · [📖 Walkthrough](docs/demo-script.md) · [🧪 Model Evaluation](docs/ai-workflow.md#ai-evaluated-model-results)**

</div>

[![GTMFlow Today dashboard showing Loopline Software as a 100/100 match and a Quanta Analytics draft waiting for review](docs/assets/screenshots/today.png)](docs/assets/screenshots/today.png)

---

## 📋 Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Tech Stack](#tech-stack)
- [System Architecture](#system-architecture)
- [Getting Started](#getting-started)
- [Configuration](#configuration)
- [API Reference](#api-reference)
- [Project Structure](#project-structure)
- [Deployment](#deployment)
- [Authors](#authors)

---

## 🎯 Overview <a id="overview"></a>

**GTMFlow AI** helps you decide who to contact first and what to say. Describe what you sell, import a list of companies and see which leads match your ideal customer profile. Open any lead to see what drove its score, what information is missing and which facts support its draft.

A **Next.js** dashboard brings the next action for each lead into one place. **FastAPI** handles imports, scoring and approvals. A **PostgreSQL** job queue lets a separate Python worker prepare drafts while you keep reviewing other leads.

> **Try it in two minutes** — Open the [live demo](https://gtmflow-ai-production.up.railway.app) and choose **Try the demo**. On **Today**, select **Draft email** for Loopline Software. Edit the subject, save the revision, approve it and copy the body. Each guest starts with 10 fictional companies, two Hot matches and one draft waiting for review.

The demo uses local templates and simulates Slack messages. Use a private workspace to import your own contacts and customize your seller profile. **You send the approved email from your own mail client.**

### 📸 Screenshots <a id="screenshots"></a>

Explore the same ten fictional companies across the live demo. Select any screenshot to enlarge it or [view the mobile dashboard](docs/assets/screenshots/today-mobile.png).

| **Leads** · Compare fit scores | **Assistant** · Inspect a shortlist |
| :---: | :---: |
| [![Leads sorted by fit with priority filters and the draft stage for each company](docs/assets/screenshots/leads.png)](docs/assets/screenshots/leads.png) | [![Two shortlisted companies with the facts behind their scores and gaps in the data](docs/assets/screenshots/assistant.png)](docs/assets/screenshots/assistant.png) |
| **Outreach** · Review an email | **Insights** · Track progress |
| [![Quanta Analytics email draft alongside the contact details and facts used to write it](docs/assets/screenshots/outreach.png)](docs/assets/screenshots/outreach.png) | [![Insights showing two Hot matches, eight Cold matches and one draft awaiting review](docs/assets/screenshots/insights.png)](docs/assets/screenshots/insights.png) |

### Key Objectives

- **Prioritize leads** — explain the match between each company and the seller's target customers.
- **Ground every draft** — show the company facts and seller claims behind the suggested message.
- **Keep approval in your hands** — review the exact version you plan to use.
- **Protect contact preferences** — honor opt-outs across edits, imports and background jobs.
- **Measure follow-up** — distinguish drafts, internal handoffs and customer conversations.

---

## ✨ Features <a id="features"></a>

### 📥 Lead Import & Data Quality

- **Single leads or full lists** — enter a contact, paste CSV text or upload up to 50,000 data rows in a 20 MiB file.
- **Import preview** — map columns, check duplicate contacts and download errors with row numbers before saving.
- **Duplicate handling** — skip repeats or fill missing fields while keeping different contacts at the same company separate.
- **Recovery** — resume an interrupted import by ID or retry ranking without uploading the list again.

### 🔍 Lead Scoring & Search

- **Weighted fit score** — compare industry, company size, location, contact role and keywords against the active seller profile.
- **Evidence coverage** — show **Needs data** when less than half of the configured weight has known values. A Hot score reflects fit with your target profile. Buying interest still needs confirmation.
- **Workspace search** — filter by company, contact, priority and stage. Return from a lead with your search, page and selections intact.

> **Example** — If you target a specific industry and company size, an industry match with unknown size earns 35 of 60 points. That gives the lead a score of **58/100 (Warm)**. Confirming headcount is the next useful step.

### 🤖 AI Outreach Assistant

- **Natural-language search** — try *“Find three Hot healthcare leads.”* GTMFlow applies both filters before the assistant reviews any candidates.
- **LangGraph workflow** — search, inspect the evidence and propose up to five leads from one import of up to 5,000 eligible records. Unsupported conditions trigger a clarification.
- **Background drafting** — confirm the shortlist, then follow progress as the worker reports generated, skipped, blocked and failed items.

### ✍️ Draft Generation & Review

- **Personalized emails** — choose tone and length, include your signature and inspect the facts behind the message.
- **Version history** — edit, regenerate, approve or reject a draft. A new revision needs a new approval, and unresolved placeholders block approval.
- **Copy & export** — copy the subject or body, or download the approved draft. GTMFlow leaves email delivery to you.
- **Optional Slack handoff** — preview the workspace, channel and exact message. Repeating a confirmed delivery returns the previous result. Uncertain deliveries require review before a retry.

### 🔐 Private Workspaces & Insights

- **Isolated accounts** — every user has a separate workspace. Guests can reset their temporary sample data without affecting private accounts.
- **Follow-up reminders** — schedule a reminder on a lead and see upcoming or overdue work on **Today**.
- **Outcome tracking** — mark leads contacted, replied or converted. **Insights** counts unique leads separately from draft versions, Slack deliveries and simulations.

### 🧪 Model Training & Market Analysis

Two offline projects explore lead selection and draft quality.

- **[Qwen3-4B fine-tuning](docs/ai-workflow.md#ai-evaluated-model-results)** — trained a LoRA adapter on 419 reviewed examples. In a blind comparison, one AI reviewer accepted 49 of 71 adapter outputs and 1 of 71 base-model outputs. The evaluation covered two industries and one seller profile. Only 14 of 36 adapter emails passed, which makes human review especially important.
- **[PySpark market analysis](docs/engineering-log/pdl-analytics.md)** — processed **32,330,231 records** and identified **961,885 unique eligible companies** across healthcare and real estate. The Spark and Python results agreed across all 104 segment and region groups.

---

## 🛠️ Tech Stack <a id="tech-stack"></a>

### Frontend

- **Next.js 15** (App Router) — dashboard, lead search, review pages and same-origin API proxy
- **React 19** + **TypeScript** — typed forms, filters and background job progress
- **Tailwind CSS 3** — responsive lead cards, tables and keyboard focus styles

### Backend

- **Python 3.12** + **FastAPI** — HTTP API, authentication and CSV ingestion
- **SQLAlchemy** + **Alembic** — workspace-scoped queries and database migrations
- **Pydantic v2** — validation for requests, seller profiles and structured model output
- **PostgreSQL 16** + **psycopg** — lead records, draft history, reviews and durable jobs

### AI & Data

- **LangChain** + **LangGraph** — model integration and the lead-selection workflow
- **OpenAI** or a separately hosted **Qwen3-4B LoRA** adapter — optional private drafting providers
- **PySpark** + **Parquet** — offline deduplication and market coverage analysis

### Infrastructure

- **Docker** — local PostgreSQL
- **Railway** — frontend, API, background worker and PostgreSQL
- **GitHub Actions** — pytest, Vitest, TypeScript, production builds and release verification
- **Playwright** — browser checks for desktop, mobile and keyboard workflows

---

## 🏗️ System Architecture <a id="system-architecture"></a>

```mermaid
flowchart TD
    Web["Next.js dashboard"] -->|"/api"| API["FastAPI"]
    API -->|"Leads, reviews and jobs"| DB[("PostgreSQL")]
    DB -->|"Queued work"| Worker["Python worker"]
    Worker -->|"Results and progress"| DB
    API --> Planner["LangGraph assistant"]
    API --> Draft["Draft generation"]
    Worker --> Draft
    Draft --> Local["Local templates"]
    Draft --> Hosted["OpenAI or hosted Qwen3 LoRA"]
    API -->|"Confirmed handoff"| Slack["Slack"]
```

### Data Flow — Outreach Pipeline

1. **Define** — activate a seller profile with target customers, product details and approved claims.
2. **Import** — validate the records, resolve duplicates and apply contact preferences.
3. **Rank** — calculate fit and evidence coverage. Show why each company received its priority.
4. **Select** — choose leads directly or review the assistant's suggested shortlist.
5. **Generate** — prepare the email and save the source facts, model and seller revision alongside it.
6. **Review** — check the wording, edit the draft and approve the saved version.
7. **Follow up** — copy or export the email, set a reminder and record the outcome when it happens.

### Background Jobs

The worker claims a job, processes its leads and saves each result. If a worker stops, another can resume unfinished work after the lease expires. The dashboard polls for progress. The worker checks the database schema before claiming work during a deployment.

[Architecture guide](docs/architecture.md) · [Scoring formula](docs/scoring-model.md) · [Technical diagrams and experiments](docs/technical-reference.md)

---

## 🚀 Getting Started <a id="getting-started"></a>

<a id="local-setup"></a>

**Prerequisites** — [Docker](https://docs.docker.com/get-docker/), [Python 3.12](https://www.python.org/downloads/) and [Node.js 24](https://nodejs.org/).

Clone the repository and open three terminals in its root directory. The local demo runs without paid model keys, email credentials or a Slack webhook.

```bash
git clone https://github.com/AhmedKamal-41/gtmflow-ai.git
cd gtmflow-ai
```

### 1. Backend

Start a fresh PostgreSQL instance, install the locked dependencies and apply migrations.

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

Check [API health](http://127.0.0.1:8000/api/health). For local account testing, verification and reset codes appear in the API terminal. Keep test email and insecure cookies disabled on public servers.

### 2. Background Worker

In a second terminal, connect the worker to the same database.

```bash
cd backend
export DATABASE_URL=postgresql+psycopg://postgres:local-demo-only@127.0.0.1:55432/gtmflow_demo
export USE_MOCK_AI=true AGENT_PROVIDER=mock OPENAI_API_KEY= SLACK_WEBHOOK_URL= SMTP_HOST=
.venv/bin/python -m app.jobs.worker
```

### 3. Frontend

In a third terminal, start the web app.

```bash
cd frontend
npm ci
cp -n .env.example .env.local
npm run dev -- --hostname 127.0.0.1
```

Open **[localhost:3000](http://localhost:3000)** and choose **Try the demo**. For a private test, create an account, activate a seller profile and import [leads_sample.csv](sample_data/leads_sample.csv).

---

## ⚙️ Configuration <a id="configuration"></a>

Use [`backend/.env.example`](backend/.env.example) and [`frontend/.env.example`](frontend/.env.example) as templates. Keep credentials in local environment files or deployment settings.

| Component | Settings | Purpose |
| --- | --- | --- |
| API & worker | `DATABASE_URL` | Use the same PostgreSQL database for both services. |
| Web app | `API_PROXY_TARGET`, `NEXT_PUBLIC_API_BASE_URL` | Set the API origin and leave the public base URL empty for same-origin requests. |
| Accounts | `GUEST_ACCESS_ENABLED`, `SELF_SIGNUP_ENABLED` | Control guest access and private registration independently. |
| Email | `SMTP_HOST`, `SMTP_PORT`, `EMAIL_FROM` | Deliver verification and recovery codes through the configured SMTP account. |
| Drafting | `USE_MOCK_AI`, `AI_PROVIDER` | Choose local templates, OpenAI or a hosted LoRA adapter. |
| Assistant | `AGENT_PROVIDER`, `AGENT_MODEL` | Configure lead selection independently from email generation. |
| Slack | `SLACK_WEBHOOK_URL`, `SLACK_WORKSPACE_ID`, `SLACK_WORKSPACE_NAME`, `SLACK_CHANNEL_NAME`, `PUBLIC_APP_URL` | Bind one private workspace to a destination and a public HTTPS review link. |

Guest sessions always use local rules, template drafts and simulated handoffs. Public registration and password recovery require a working email provider. See [integration settings](docs/integrations.md) for setup and testing.

---

## 📚 API Reference <a id="api-reference"></a>

FastAPI serves [Swagger UI](http://localhost:8000/docs) and [ReDoc](http://localhost:8000/redoc) after sign-in. Authenticated writes require the session cookie and `X-CSRF-Token` header.

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Check API availability |
| `POST` | `/api/auth/guest` | Start a temporary sample workspace |
| `POST` | `/api/seller-profile/activate` | Activate a reviewed seller profile |
| `POST` | `/api/batches/preview` | Inspect CSV rows, duplicates and validation errors |
| `POST` | `/api/batches/upload` | Import a lead list |
| `GET` | `/api/inbox` | Search and filter workspace leads |
| `POST` | `/api/batches/{batch_id}/fit-score` | Rank an import against the active profile |
| `POST` | `/api/assistant/plan` | Propose a shortlist for review |
| `POST` | `/api/batches/{batch_id}/jobs` | Queue a background task |
| `GET` | `/api/jobs/{job_id}` | Check progress and outcomes |
| `POST` | `/api/leads/{lead_id}/generate-outreach` | Generate a new email draft |
| `POST` | `/api/leads/{lead_id}/approve-outreach` | Approve the exact saved draft |
| `GET` | `/api/leads/{lead_id}/push-preview` | Preview the Slack message and destination |
| `POST` | `/api/leads/{lead_id}/push` | Confirm the handoff |
| `POST` | `/api/leads/{lead_id}/activity` | Record contact, a reply, a conversion or a reminder |
| `GET` | `/api/metrics/dashboard` | Retrieve workspace metrics |

[Full API reference](backend/README.md#api-endpoints) · [Reporting definitions](docs/metrics.md)

---

## 📁 Project Structure <a id="project-structure"></a>

- [**`backend/`**](backend/) — FastAPI application and worker
  - [`app/api/`](backend/app/api/) — authentication, imports, reviews and reporting
  - [`app/ai/`](backend/app/ai/) — model clients, prompts and quality checks
  - [`app/services/`](backend/app/services/) — assistant, ranking, draft review and delivery logic
  - [`app/jobs/`](backend/app/jobs/) — queue, worker and job handlers
  - [`app/scoring/`](backend/app/scoring/) — fit scoring and evidence coverage
  - [`app/models/`](backend/app/models/) · [`app/schemas/`](backend/app/schemas/) — database models and API contracts
  - [`alembic/`](backend/alembic/) · [`tests/`](backend/tests/) — migrations and regression tests
- [**`frontend/`**](frontend/) — Next.js application
  - [`src/app/`](frontend/src/app/) — Today, Leads, Assistant, Imports, Insights and Settings
  - [`src/components/`](frontend/src/components/) · [`src/lib/`](frontend/src/lib/) — shared UI and API client
- [**`training/`**](training/) — LoRA training and evaluation
- [**`sample_data/`**](sample_data/) — example CSV files
- [**`docs/`**](docs/) — architecture, integrations and [engineering log](docs/engineering-log/README.md)

---

## ☁️ Deployment <a id="deployment"></a>

- **Frontend → Railway** — build the Next.js app with `npm ci && npm run build`. Set the proxy target before building.
- **Backend → Railway** — run `alembic upgrade head` before starting the FastAPI service. Keep the API and worker on the same release.
- **Worker → Railway** — run `python -m app.jobs.worker` against the same PostgreSQL instance. The worker waits for migrations before claiming jobs.
- **GitHub Actions** — the [release workflow](.github/workflows/release.yml) checks SQLite and PostgreSQL, tests and builds the frontend, then exercises migrations and the worker through the production web build.

The [release guide](docs/deployment.md#browser-journeys) includes browser tests at **360, 390 and 1280 pixels**. Read the [workspace migration guide](docs/workspace-migration.md) before upgrading an existing shared database.

[Deployment guide](docs/deployment.md) · [Dependency security](docs/dependency-security.md) · [Project history](PROJECT.md)

---

## 👥 Authors <a id="authors"></a>

- **Ahmed Ali** — [GitHub](https://github.com/AhmedKamal-41)

---

<div align="center">

**Made with ❤️ for founders and sales teams**

[⭐ Star this repo](https://github.com/AhmedKamal-41/gtmflow-ai) · [🚀 Try GTMFlow AI](https://gtmflow-ai-production.up.railway.app)

</div>
