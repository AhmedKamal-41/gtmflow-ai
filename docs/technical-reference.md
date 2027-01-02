# Technical reference

[Current setup](../README.md) · [Model evidence](ai-workflow.md) · [Release checks](deployment.md)

## System architecture

```mermaid
flowchart TB
    UI["Browser<br/>Next.js 15 pages"] -->|"session cookie<br/>+ X-CSRF-Token"| Proxy["Next.js server<br/>same-origin /api proxy"]
    Proxy --> API["FastAPI<br/>auth · CSRF · roles<br/>workspace scope"]

    API <-->|"data, audit events,<br/>job queue"| PG[("PostgreSQL 16")]
    PG <-->|"leased jobs,<br/>item results"| Worker["Job worker<br/>app.jobs.worker"]

    API --> Gen
    Worker --> Gen
    API --> Ledger
    Worker --> Ledger

    subgraph Gen["Drafting model"]
        direction LR
        LoRA["Fine-tuned qwen3-4b-lora-v1<br/>(opt-in)"]
        Mock["Demo generator<br/>(default and fallback)"]
        OpenAI["OpenAI<br/>(opt-in)"]
    end

    Ledger["Delivery ledger<br/>claim before send"] --> Slack["Slack webhook<br/>(real only after preview)"]
```

With the recommended proxy, the browser uses the frontend origin. The Next.js server proxies `/api` to FastAPI, so the
session cookie can stay `HttpOnly`, `SameSite=Lax` and `Secure`. The API and the worker apply the
same gates (approval, eligibility, delivery claim) because they call the same service functions.

## Data model

PostgreSQL stores application state, including the job queue and delivery ledger. Alembic manages schema revisions. The diagram is a **conceptual** view of the core workflow. Entity and
field names are simplified and do not match the physical tables one-to-one.

```mermaid
erDiagram
    IMPORT ||--o{ LEAD : contains
    ACCOUNT ||--o{ IMPORT : owns
    ACCOUNT ||--o{ CONTACT_SUPPRESSION : records
    LEAD ||--o{ FIT_SCORE : "fit-scored as"
    LEAD ||--o{ DRAFT : has
    DRAFT ||--o{ DRAFT : "revised into"
    SELLER_PROFILE ||--o{ DRAFT : grounds
    SELLER_PROFILE ||--o{ PROFILE_ACTIVATION : "activated by"
    DRAFT ||--o{ REVIEW : "decided in"
    DRAFT ||--o{ DELIVERY : "approved for"
    LEAD ||--o{ DELIVERY : "routed by"
    IMPORT ||--o{ JOB : "processed by"
    JOB ||--o{ JOB_ITEM : contains
    LEAD ||--o{ JOB_ITEM : "worked in"
    ACCOUNT ||--o{ SESSION : "signs in with"
    ACCOUNT ||--o| EMAIL_CODE : "verifies with"
    ACCOUNT ||--o{ JOB : queues
    LEAD ||--o{ AUDIT_EVENT : "history of"

    IMPORT {
        uuid id PK
        string name
        string state
        string import_key UK
    }
    LEAD {
        uuid id PK
        uuid import_ref FK
        uuid workspace_id
        string contact_key
        datetime archived_at
        datetime deleted_at
        string company
        string contact
        string disposition
        json extra_columns
    }
    FIT_SCORE {
        uuid id PK
        int fit_points
        float evidence_coverage
        string fit_band
        string rubric_version
    }
    DRAFT {
        uuid id PK
        string kind "summary or outreach"
        json body
        string writer_model
        string inputs_digest
        uuid profile_ref FK
    }
    REVIEW {
        uuid id PK
        string decision
        string body_digest "exact content approved"
        string reviewer
    }
    DELIVERY {
        uuid id PK
        string claim_key UK "one per approved attempt"
        string outcome "pending, delivered, failed, unknown"
        string channel_mode "mock or real"
    }
    JOB {
        uuid id PK
        string job_kind
        string state
        datetime lease_until
        string dedupe_key UK
    }
    ACCOUNT {
        uuid id PK
        string login UK
        string role "operator, viewer, guest"
        string password_digest
    }
    SESSION {
        uuid id PK
        string token_digest UK
        datetime expires
    }
```

Not shown: rate-limit counters, the company-data provenance tables (source snapshots, import runs,
company identities) and the model-work tables (split manifests, annotation candidates, training
annotations).

The account UUID scopes the visible workspace. Holds are also stored independently of the lead so later imports can honor them. See [workspace migration](workspace-migration.md).

## Grounded generation and review

```mermaid
flowchart TB
    Context["<b>Generation context</b><br/>record facts: fact-company_name, fact-industry, …<br/>seller capabilities: cap-1, cap-2, …<br/>approved claims · stated unknowns: budget, intent, tools"]

    subgraph Pipeline["Generation and checks"]
        direction LR
        P["Prompt grounded-v2<br/>+ output schema v2"] --> M["Drafting model<br/>fine-tuned · demo · OpenAI"]
        M --> V{"Cited ids ⊆<br/>context ids?"}
        V -->|no| X["Rejected,<br/>not stored"]
        V -->|yes| Q["Runtime checks<br/>runtime-checks-v1"]
    end

    subgraph Review["Storage and review"]
        direction LR
        S["Stored AI output<br/>prompt, model, adapter,<br/>input hash, seller revision"] --> R["Approve / reject<br/>bound to content hash"]
    end

    Context --> Pipeline
    Pipeline --> Review
```

The company-fit score is labeled "not evidence of interest", and the model is instructed to ask
rather than assume. The runtime checks come from the phrasings the blind evaluation identified as
problems; they flag a draft for the reviewer rather than silently rewriting it.

## Slack delivery ledger

```mermaid
sequenceDiagram
    participant Op as Private operator
    participant API as Delivery service
    participant DB as PostgreSQL
    participant Slack as Slack webhook

    Op->>API: preview message
    API-->>Op: text, mode, destination, preview hash
    Op->>API: confirm with preview hash
    API->>API: check approval, preview, eligibility, priority override
    API->>DB: INSERT claim (unique delivery_key) and commit
    alt claim already exists
        DB-->>API: existing claim
        API-->>Op: replay stored outcome (no send)
    else new claim
        API->>Slack: POST message
        alt 2xx
            API->>DB: status = success
        else error response
            API->>DB: status = failed
        else timeout or connection lost
            API->>DB: status = unknown
            Note over Op,DB: Never resent automatically.<br/>An operator checks the channel and resolves it:<br/>POST /api/pushes/{id}/resolve
        end
        API-->>Op: outcome
    end
```

The guarantee is *at most one send per claimed attempt*. It is not exactly-once, because Slack
webhooks have no idempotency key; that is why an uncertain outcome becomes a person's decision.

## Fine-tuned model

| Item | Detail |
|---|---|
| Base model | `Qwen/Qwen3-4B-Instruct-2507`, pinned revision, Apache-2.0 |
| Method | bf16 LoRA, r = 16, alpha = 32, on all attention and MLP projections; no quantization |
| Data | 419 training, 74 validation and 71 test examples, split by company group and frozen by sha256. Training references were reviewed by AI, with 5 human decisions |
| Training | 3 epochs on one rented L4: 63 minutes, $0.61 |
| Held-out test | Factual support 0.986, missing-information handling 1.000, automated writing checks 1.000 |
| Blind AI review | 49 of 71 drafts (69%) acceptable as-is: summaries 35 of 35, outreach 14 of 36. Base model: 1 of 71 |
| Integration | The app's own client against a temporary L4 pod: all 8 acceptance criteria passed, median 22.6 s per request; the pod deleted itself |
| In the app | Optional drafting model (`AI_PROVIDER=qwen3-4b-lora-v1`). A cached availability check uses a 3-second timeout. With `LORA_FALLBACK_TO_MOCK=true`, the labeled demo generator is used while the server is offline |

```mermaid
flowchart TB
    subgraph Build["Data and training"]
        direction LR
        A["AI-reviewed<br/>candidates"] --> B["Correction policy v2<br/>example weights"]
        B --> C["Frozen splits<br/>train / val / test<br/>by sha256"]
        C --> D["LoRA training<br/>validation loss,<br/>early stopping"]
    end
    subgraph Prove["Evaluation and integration"]
        direction LR
        E["Held-out generation<br/>test split, both systems"] --> F["Automatic criteria<br/>+ blind AI review"]
        F --> G["Runtime checks<br/>from the failure analysis"]
        G --> H["LoraClient in the app<br/>verified on a temporary GPU"]
    end
    Build --> Prove
```

The small test set received automated and AI evaluations. The repository omits weights and datasets. See [training](engineering-log/phase8-training-handoff.md),
[evaluation](engineering-log/phase9-evaluation-handoff.md),
[integration](engineering-log/phase10-integration-handoff.md), and the
[training code](../training/README.md).

## Technology stack

### Backend

| Concern | Technology | Purpose |
|---|---|---|
| Language | Python 3.12 | Backend and training code |
| Web framework | FastAPI 0.141 | API, dependency-injected auth, OpenAPI docs |
| ORM / migrations | SQLAlchemy 2.1, Alembic 1.20 | Data access and explicit, versioned migrations |
| Validation | Pydantic 2.13, pydantic-settings | Request and response schemas, typed configuration |
| Database driver | psycopg 3 | PostgreSQL access |
| HTTP client | httpx | Slack webhooks, OpenAI-compatible inference |
| AI workflow | LangGraph and LangChain | Lead selection, OpenAI tool calls and structured drafting |
| Server | Uvicorn | ASGI server |
| Dependencies | `requirements-lock.txt` | Hash-locked install (`--require-hashes`) |

### Frontend

| Concern | Technology | Purpose |
|---|---|---|
| Framework | Next.js 15 (App Router), React 19 | Pages and the same-origin API proxy |
| Language | TypeScript 5 (strict) | Typed API client and components |
| Styling | Tailwind CSS 3 | Design tokens and layout |
| Tests | Vitest, Testing Library, jsdom | Page, component and API-client tests |

### AI and model work

| Concern | Technology | Purpose |
|---|---|---|
| Drafting model | `qwen3-4b-lora-v1` (Qwen3-4B + LoRA) | Grounded summaries and outreach |
| Serving | OpenAI-compatible server (`serve.py`) | Adapter inference for the app's `LocalLoRAClient` |
| Fallback | Deterministic demo generator | Default local generator and optional offline fallback |
| Hosted alternative | OpenAI (opt-in) | Paid, per-request alternative |
| Fine-tuning | PyTorch, transformers, PEFT | LoRA training of Qwen3-4B |
| GPU runs | RunPod, self-deleting pods | Training, evaluation and the acceptance test |

### Infrastructure and tooling

| Concern | Technology | Purpose |
|---|---|---|
| Database | PostgreSQL 16 (SQLite for quick tests) | All state, including the job queue |
| CI | GitHub Actions | Backend, frontend, training and release-verification workflows |
| Release check | `backend/scripts/verify_release.py` | Synthetic release flow against an isolated database |

## Historical screenshots

These earlier captures illustrate the design before private workspaces. The current [demo](demo-script.md) uses a new sign-in and review flow.

[import-detail](screenshots/import-detail.png) · [imports](screenshots/imports.png) · [insights](screenshots/insights.png) · [lead-review](screenshots/lead-review.png) · [lead-send](screenshots/lead-send.png) · [leads](screenshots/leads.png) · [login](screenshots/login.png) · [settings](screenshots/settings.png) · [today](screenshots/today.png) · [verify-email](screenshots/verify-email.png)
