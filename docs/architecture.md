# MailPilot architecture

MailPilot watches one Gmail inbox, classifies each new email, extracts structured
details, and proposes actions. **The LLM proposes, deterministic code decides**: the
model only ever returns a validated JSON proposal; plain Python (the policy engine)
decides whether an action auto-runs, waits for a human, or is blocked.

## Components

| Component | Tech | Responsibility |
|---|---|---|
| `api` | FastAPI | Dashboard JSON API, auth, CSRF, approvals, undo/retry |
| `worker` | Celery | Runs the pipeline (`process_email`) and executors (`execute_action`) |
| `beat` | Celery beat | Schedules Gmail polling (every `POLL_INTERVAL_SECONDS`), the sweep for lost work, and body purging |
| `postgres` | PostgreSQL 16 | System of record: emails, classifications, actions, append-only audit log |
| `redis` | Redis 7 | Celery broker / result backend |
| `frontend` | Next.js (App Router) | Reviewer dashboard; proxies `/api/*` to the API so cookies stay first-party |

```mermaid
flowchart LR
    Gmail[(Gmail inbox)] -->|history API poll| Beat[Celery beat]
    Beat --> Poller[ingestion.poller]
    Poller -->|dedupe by gmail_message_id| DB[(PostgreSQL)]
    Poller -->|enqueue| Worker[Celery worker]
    Worker --> Parse[parsing: sanitize, reply-chain, PDF text, truncate]
    Parse --> Heur[security: injection heuristics]
    Parse --> LLM[llm.classify: provider abstraction]
    LLM --> Evidence[security: evidence check]
    Evidence --> Propose[proposals: category -> candidate actions, payload builders]
    Heur --> Policy
    Propose --> Policy[policy engine + rules.yaml]
    Policy -->|low| Exec[executors]
    Policy -->|medium/high| Queue[approval queue]
    Policy -->|blocked| Review[blocked / review]
    Queue -->|approve / edit / reject| API[FastAPI]
    API --> Exec
    Exec --> External[(Gmail labels & drafts, Sheets, Calendar, HubSpot, internal tickets/CRM)]
    Worker & API & Exec --> Audit[(audit_events, append-only)]
    UI[Next.js dashboard] -->|/api proxy| API
```

## Module map (backend/app)

| Package | Contents |
|---|---|
| `config.py` | `Settings` (pydantic-settings). Every threshold, ID and secret comes from env. |
| `db/` | SQLAlchemy 2.0 models, enums, session factory. Alembic migrations in `backend/alembic/`. |
| `schemas/` | Pydantic v2 models: email DTOs, LLM wire output, category-specific extraction (discriminated union), action payloads, API DTOs. |
| `ingestion/` | Gmail client wrapper, history-API poller, dedupe, OAuth token loading. |
| `parsing/` | HTML-to-text sanitizer, reply-chain splitter, PDF text extraction, truncation. |
| `security/` | Invisible-character sanitizer, prompt-injection heuristics, evidence check. |
| `llm/` | `LLMProvider` interface, Anthropic, Groq and mock providers, versioned prompts, `classify`, `draft`, cost table, `llm_calls` logging. |
| `proposals/` | Category -> candidate action mapping, payload builders (config + validated fields only), idempotency keys. |
| `policy/` | `rules.yaml`, its Pydantic model, and the deterministic policy engine. |
| `executors/` | One executor per action type (live + mock), registry, execution service (idempotency, retries, undo). |
| `alerts.py` | Works out current problems (silent worker, failing Gmail polling, failed work) and posts new ones to an optional webhook. |
| `audit/` | `record_event()` — the only writer of `audit_events`. |
| `workers/` | Celery app, beat schedule, tasks. |
| `api/` | Routes, session auth, CSRF, login rate limiting. |
| `pipeline/` | `analyze` (pure decision core, shared by the worker, seed script and eval runner), `process` (stores its result), `duplicates` (the same invoice in another email), `review` (approve, edit, reject, retry, reprocess), `retention` (body purge). |

## Data flow for a single email

```mermaid
sequenceDiagram
    autonumber
    participant B as Beat
    participant P as Poller
    participant DB as Postgres
    participant W as Worker (pipeline)
    participant L as LLM provider
    participant PE as Policy engine
    participant X as Executor
    participant R as Reviewer (UI/API)

    B->>P: poll_gmail (every 60s)
    P->>P: history.list since last historyId
    P->>DB: INSERT email (unique gmail_message_id) + audit email.ingested
    P->>W: process_email(email_id)
    W->>W: sanitize HTML, strip invisible chars, split reply chain, PDF text, truncate
    W->>W: injection heuristics (pattern scan)
    W->>L: classify_v1 prompt, email wrapped in email_content tags
    L-->>W: JSON (validated by Pydantic, one retry on schema error)
    W->>W: evidence check: drop fields whose span is not in the email
    W->>DB: classification + llm_call + audit email.classified (+ injection.flagged)
    W->>W: map category -> candidate actions, build payloads from config + validated fields
    W->>PE: evaluate(action, classification, heuristics)
    PE-->>W: tier + rule ids + reasons
    W->>DB: proposed_actions + audit action.proposed, policy.decided
    alt tier low and kill switch off
        W->>X: execute_action (idempotent, 3 attempts, backoff)
        X->>DB: action_executions + audit action.executed / action.failed
    else medium / high
        R->>DB: approve / edit-and-approve / reject (+ approvals row, audit)
        R->>X: execute on approval
    else blocked
        R->>DB: reject only (or reprocess)
    end
```

## Key invariants

1. **Fixed action allowlist.** `ActionType` is a closed enum; the executor registry maps each value to
   exactly one class. There is no generic tool call, no send, forward or delete of email.
2. **No destinations from content.** Sheet ID, calendar ID, label names and CRM backend come from
   config. Reply drafts go only to the `From` header address recorded at ingestion.
3. **Exactly-once.** `emails.gmail_message_id` is unique; `proposed_actions.idempotency_key` is unique
   (`sha256(gmail_message_id | action_type | canonical payload)`); executors return the prior successful
   execution instead of running twice.
4. **Append-only audit.** A Postgres trigger raises on `UPDATE`/`DELETE` of `audit_events`.
5. **Mock everywhere.** `LLM_PROVIDER=mock` and `EXECUTOR_MODE=mock` run the whole system with no
   credentials; tests and the default dev setup use them.

## Status model

`emails.status`: `new -> processing -> processed | failed | skipped`.

`proposed_actions.status`:

```mermaid
stateDiagram-v2
    [*] --> auto_approved: tier low
    [*] --> pending_approval: tier medium/high or kill switch
    [*] --> blocked: injection suspected
    pending_approval --> approved: approve / edit-and-approve
    pending_approval --> rejected
    blocked --> rejected
    auto_approved --> executing
    approved --> executing
    executing --> executed
    executing --> failed: after 3 attempts
    failed --> executing: manual retry
    executed --> undone: within 24h
    failed --> rejected
```

## Folder structure

```
.
├── README.md, .env.example, docker-compose.yml, Makefile
├── backend/            FastAPI app, Celery workers, Alembic, tests
├── frontend/           Next.js dashboard
├── eval/               datasets, runner, metrics, results history
├── docs/               architecture.md, security.md, policy.md, deployment.md
└── .github/workflows/  ci.yml, eval.yml
```

Design choices that are not obvious are listed in the README ("Design notes").
