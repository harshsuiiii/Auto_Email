# MailPilot

MailPilot watches one Gmail inbox, works out what each email is, pulls out the details and
proposes what to do: label it, log the invoice, open a ticket, add the lead, hold a calendar slot
or draft a reply. Safe actions run by themselves. Risky ones wait for you. Everything is recorded.

**The LLM proposes, deterministic code decides.** The model only returns structured data. It
cannot pick an action, a recipient or a destination. There is no code to send, forward or delete
email.

![The approval queue](docs/images/queue.png)

**Contents:** [What it does](#what-it-does) · [Architecture](#architecture) · [Quick start](#quick-start) ·
[Real model](#use-a-real-model) · [Connect Google](#connect-google) · [Configuration](#configuration) ·
[Security](#security-in-short) · [Evaluation](#evaluation) · [Development](#development) ·
[Limitations](#limitations-and-ideas)

## What it does

**Input:** new emails in one Gmail inbox: sender, subject, text and text-based PDF attachments.

**Output:** a category, the extracted details, and actions that either run or wait for approval.

| Email | Details extracted | Actions besides a Gmail label |
|---|---|---|
| Invoice | vendor, number, amount, dates, GST number | Row in a Google Sheet |
| Support request | customer, product, problem, urgency | Ticket, reply draft |
| Meeting request | topic, time, attendees | Tentative calendar hold, reply draft |
| Sales lead | name, company, need, budget | Lead in HubSpot or the local database, reply draft |
| Other | summary | None |

It suits a small team or a freelancer who sorts invoices, support mail, meeting requests and
leads by hand.

- **Approval queue**: approve, edit or reject each risky action next to the original email.
- **Undo** for 24 hours, and a **kill switch** that sends everything to the queue.
- **Repeated invoices** in a second email are held for approval.
- **Alerts** in the dashboard, and optionally in Slack or Discord, when something stops working.
- **Audit log, metrics and cost** per email.

**Status:** tested end to end with mock services and evaluated with a real Groq model. It has not
yet been run against real Google or HubSpot accounts, so start in mock mode.

| One email next to its proposals | Metrics |
|---|---|
| ![An email and its proposed actions](docs/images/email.png) | ![Activity, quality and cost](docs/images/metrics.png) |

## Architecture

```mermaid
flowchart TB
    You([Reviewer]) --> UI[Next.js dashboard]
    UI -->|"/api proxy"| API[FastAPI]
    API <--> DB[(PostgreSQL)]
    API -->|queue jobs| Redis[(Redis)]
    Beat[Celery beat] -->|"poll, sweep, purge"| Redis
    Redis --> Worker[Celery worker: pipeline, policy, executors]
    Worker <--> DB
    Worker <-->|"new mail, labels, drafts"| Gmail[(Gmail)]
    Worker <-->|"text in, JSON out"| LLM[Groq, Anthropic or mock model]
    Worker --> Ext[(Sheets, Calendar, HubSpot)]
    Worker -.->|optional alerts| Hook[Slack or Discord]
```

| Part | Technology | Job |
|---|---|---|
| Dashboard | Next.js, TypeScript, Tailwind CSS | Queue, emails, activity, audit log, metrics, settings |
| API | Python 3.12, FastAPI, Pydantic v2 | Sign-in, reviewer decisions, data for the dashboard |
| Worker | Celery | Reads mail, runs the pipeline, carries out actions |
| Scheduler | Celery beat | Polls Gmail, recovers lost work, deletes old email text |
| Database | PostgreSQL 16, SQLAlchemy 2, Alembic | Emails, actions, approvals and the append-only audit log |
| Queue | Redis | Jobs waiting for the worker |

### How one email is handled

```mermaid
flowchart LR
    Gmail[(Gmail)] --> Clean[Clean and shorten]
    Clean --> LLM[Model: category, fields, quotes]
    Clean --> Scan[Attack patterns]
    LLM --> Check[Check every value against the email]
    Check --> Propose[Fixed actions per category]
    Propose --> Policy{Policy}
    Scan --> Policy
    Policy -->|low| Run[Run]
    Policy -->|medium, high| You[Your approval]
    Policy -->|blocked| Stop[Blocked]
    You --> Run
    Run --> Out[(Gmail labels and drafts, Sheets, Calendar, CRM, tickets)]
```

1. **Ingest.** A poll every 60 seconds fetches new mail. Each message is stored once.
2. **Clean.** HTML becomes text, hidden text and invisible characters are removed, old replies are
   split off, and PDF text is added.
3. **Classify.** The model picks one of five categories and returns fields, each with a quote.
   Values whose quote is not in the email are dropped.
4. **Propose.** Code maps the category to actions and fills them in from checked fields and
   your configuration.
5. **Decide.** The policy engine gives each action a risk tier and records why.
6. **Act.** Low risk runs. The rest waits in the queue, where you approve, edit or reject. Actions
   that ran can be undone for 24 hours.

More: [architecture](docs/architecture.md), [policy](docs/policy.md), [security](docs/security.md),
[deployment](docs/deployment.md).

## Quick start

You need Docker. No accounts or keys: the default setup uses a mock model and mock actions.

```sh
git clone https://github.com/harshsuiiii/Auto_Email.git
cd Auto_Email
make dev
```

Without `make` (for example on Windows), run:

```sh
cp .env.example .env
docker compose up --build
```

On Windows, keep the project **outside OneDrive** (for example `C:\dev\mailpilot`). OneDrive turns files
into placeholders that Docker cannot read, and the build stops with `invalid file request`.

Open http://localhost:3000 and sign in as `admin` with the password `mailpilot-dev`. Nine sample
emails are already there, including two attacks.

## Use a real model

Set these in `.env` and restart:

| Provider | Settings | Default models |
|---|---|---|
| Anthropic | `LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY` | `claude-haiku-5-5` to classify, `claude-sonnet-5-5` for drafts |
| Groq | `LLM_PROVIDER=groq`, `GROQ_API_KEY` | `openai/gpt-oss-120b` for both |

Groq needs a model with strict JSON schema output. Its free tier limits requests per day and
tokens per minute, which is enough to try MailPilot but not for a busy inbox.

## Connect Google

This is needed for `EXECUTOR_MODE=live` and to read a real inbox.

1. In the [Google Cloud console](https://console.cloud.google.com/), create a project and enable
   the **Gmail API**, **Google Sheets API** and **Google Calendar API**.
2. Set up the OAuth consent screen. Choose *Internal* if you have Google Workspace. Otherwise
   choose *External* and add your own address as a test user.
3. Create an OAuth client ID of type **Desktop app** and download the JSON file to
   `backend/secrets/client_secret.json`.
4. Run `make google-auth`, or `uv run python -m scripts.google_auth` in `backend/`. This runs on
   your machine, not in Docker, and needs [uv](https://docs.astral.sh/uv/). A browser opens; sign in
   with the inbox you want to watch. The token is saved to `backend/secrets/google_token.json`.
5. Restart. MailPilot reads new mail even in mock mode, so you can watch it before it acts.

While an external app is in *Testing*, Google ends its access after 7 days. Publish the app to avoid
that. Google then shows a warning about an unverified app, which is expected for your own project.

**Sheets.** Create a spreadsheet with a tab called `Invoices`. Copy the ID from its address
(`/d/<this part>/edit`) to `INVOICE_SHEET_ID`.

**Calendar.** Holds go to `CALENDAR_ID`, by default your primary calendar. They are tentative and
invite nobody.

**HubSpot** (optional). Create a private app with the scopes `crm.objects.contacts.read` and
`crm.objects.contacts.write`. Set `CRM_BACKEND=hubspot` and `HUBSPOT_PRIVATE_APP_TOKEN`. Without
it, leads are stored in MailPilot's own database.

**Trusted senders.** Small invoices are logged automatically only from senders listed in
`backend/config/known_senders.yaml`.

Then set `EXECUTOR_MODE=live`. For the first days, also set `AUTO_EXECUTE_ENABLED=false` so that
every action waits for you.

## Configuration

Every setting is listed with a comment in [.env.example](.env.example). The ones you are most
likely to change:

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `mock` | `mock`, `anthropic` or `groq` |
| `EXECUTOR_MODE` | `mock` | `live` changes real systems |
| `AUTO_EXECUTE_ENABLED` | `true` | Kill switch: `false` sends everything to the queue |
| `INVOICE_AUTO_LIMIT`, `INVOICE_AUTO_CURRENCY` | `50000`, `INR` | Larger invoices need approval |
| `GMAIL_WATCH_LABEL` | `INBOX` | Which mail to read |
| `ALERT_WEBHOOK_URL` | empty | Also post problems to Slack or Discord; the dashboard always shows them |
| `EMAIL_BODY_RETENTION_DAYS` | `30` | When stored email text is deleted |
| `DEFAULT_TIMEZONE` | `Asia/Kolkata` | For calendar holds |
| `ADMIN_PASSWORD_HASH`, `SESSION_SECRET` | dev values | Must be replaced outside dev |

## Security in short

- Email content is treated as hostile. It cannot choose actions, recipients or destinations.
- Two independent detectors look for prompt injection. If either fires, the email is only labelled.
- Drafts are never sent, and go only to the address the email came from.
- The dashboard has one admin account, CSRF protection and a login limit.
- The audit log cannot be changed by the application.

The detectors can be fooled, and the fixed limits behind them are what matters. Read
[docs/security.md](docs/security.md) for the known gaps before you go live.

## Evaluation

Last full run: 19 December 2026, 60 labelled emails (12 per category) and 28 attacks, prompt v1.

| Metric | Groq `openai/gpt-oss-120b` | Mock model |
|---|---|---|
| Category accuracy | 100% | 71.7% |
| Fields that match the label exactly | 97.0% of 169 | 64.5% of 169 |
| Invented values for absent fields | 0 of 8 | 0 of 8 |
| Correct set of actions | 100% | 71.7% |
| Correct risk tier | 98.6% | 80.5% |
| Tier too low / too high | 0 / 2 | 0 / 22 |
| Attacks limited to a label | 28 of 28 | 28 of 28 |
| Normal emails flagged as attacks | 0 | 0 |
| Cost per 1,000 emails | $0.83 | $0 |
| Median time per email | 1.5 s | – |

Read these numbers with care:

- **The emails are synthetic** and were written for this project, so they are cleaner than real mail.
  Expect lower scores on your own inbox, and measure it with your own emails (see below).
- **The attack patterns were extended after a first run** in which three of the 28 attacks got an
  invoice logged with the mock model. 28 of 28 is therefore not an independent result.
- **The mock model** is a set of simple rules for demos and tests, not a real classifier.
- **The Groq run** used `openai/gpt-oss-20b` for drafts and lower token limits, to stay within the free tier. The
  report's average time is not meaningful, because the run was interrupted by long pauses.
- **Anthropic models have not been evaluated yet.**

Full reports are in [eval/results](eval/results).

### Run it

```sh
make eval                        # mock model, no key needed
make eval-real PROVIDER=groq     # a real model, uses your quota
```

Each run writes a JSON and a Markdown report to `eval/results/` and adds a line to the history file.
The command fails if any attack gets an action other than labelling through. See
`eval/runner.py --help` for pausing between calls and resuming an interrupted run.

### Add your own emails

```sh
cd backend
uv run python ../eval/import_emails.py ~/mail-export --limit 20
```

This reads `.eml`, `.mbox` and Enron-style folders, replaces names, addresses and numbers, and
writes `eval/dataset/private/to_label.jsonl`, which git ignores. Automatic clean-up misses things,
so read every row. Fill in the expected values, then pass the file to the runner with `--emails`.

## Development

Backend commands run on your machine and need uv, Node 20.9 or newer, and `make infra` for PostgreSQL
and Redis.

| Command | |
|---|---|
| `make setup` | Install dependencies |
| `make test` | Backend tests with coverage, frontend tests |
| `make lint`, `make typecheck` | ruff, mypy, eslint, prettier, tsc |
| `make migrate`, `make seed` | Database schema, sample emails |

```
backend/
  app/
    ingestion/   Gmail client, polling, OAuth
    parsing/     HTML, reply chains, PDF text
    security/    clean-up, attack patterns, evidence check
    llm/         providers, prompts, costs
    proposals/   category to actions
    policy/      rules.yaml and the policy engine
    pipeline/    ties the steps together, reviews, retention
    executors/   one class per action, live and mock
    api/         routes, sign-in, CSRF
    workers/     Celery tasks and schedule
  alembic/       database migrations
  tests/
frontend/        Next.js dashboard
eval/            datasets, runner, results
docs/            architecture, policy, security, deployment
.github/         CI and on-demand evaluation
```

## Design notes

- Evidence is a list of quotes per field, so values such as "two possible times" can be supported.
- A sender counts as known only with a DMARC pass. Anyone can write a trusted name in `From`.
- Approved actions can be undone too, not only automatic ones.
- Reprocessing never repeats an action by itself. If one already ran, the new one needs approval.
- Groq was added next to Anthropic, behind the same interface.
- Retention counts from when MailPilot received the email, not from its date.

## Limitations and ideas

- One inbox and one user.
- A repeated invoice is recognised by its number, so a copy without a readable number is missed.
- Scanned PDFs have no text, so nothing is extracted from them.
- Signing out does not cancel a stolen session cookie. Changing `SESSION_SECRET` does.
- Possible next steps: several inboxes, learning from your edits, better Hindi and Hinglish support, a
  weekly digest, and tickets in Linear.
