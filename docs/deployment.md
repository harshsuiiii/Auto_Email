# Deployment

This guide puts the backend on Render or Railway and the dashboard on Vercel. It has been written
from the code and the local containers; it has **not** been run against a real Render, Railway or
Vercel account. Menu names may differ.

## What runs where

| Service | Image and command | Public? |
|---|---|---|
| PostgreSQL 16 | managed | no |
| Redis 7 | managed | no |
| api | `backend/Dockerfile`, target `prod`, default command | yes, Vercel has to reach it |
| worker | same image, `celery -A app.workers.celery_app worker --loglevel=INFO --concurrency=2` | no |
| beat | same image, `celery -A app.workers.celery_app beat --loglevel=INFO --schedule=/tmp/celerybeat-schedule` | no |
| frontend | Vercel, root directory `frontend` | yes |

Run exactly **one** beat. Two would poll twice; nothing is processed twice, but it wastes quota.
The api applies database migrations when it starts, so deploy it before the worker.

## 1. Prepare the values

On your own machine:

1. Run `make hash-password` and keep the hash.
2. Create a session secret: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
3. For live mode, follow "Connect Google" in the README. You get `backend/secrets/google_token.json`.

## 2. Create the backend

1. Push the repository to GitHub.
2. Create PostgreSQL 16 and Redis. Use their **internal** URLs. A URL that starts with
   `postgres://` or `postgresql://` works as it is.
3. Create the api, worker and beat from the repository: root directory `backend`, Dockerfile build.
   The last stage, `prod`, is the default target. Set the commands from the table.
4. Set the health check path of the api to `/health`. Not `/health/worker`: that would restart the
   api when the worker is down.
5. Give all three the same variables:

| Variable | Value |
|---|---|
| `ENVIRONMENT` | `prod` |
| `DATABASE_URL`, `REDIS_URL` | internal URLs |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `SESSION_SECRET` | from step 1. No quotes around the hash here; they are only for `.env`. |
| `LLM_PROVIDER` and its API key | `anthropic` or `groq` |
| `EXECUTOR_MODE` | `mock` at first |
| `AUTO_EXECUTE_ENABLED` | `false` at first |
| `GOOGLE_TOKEN_JSON` | the whole content of `google_token.json`, stored as a secret |
| `ALERT_WEBHOOK_URL` | optional: a Slack or Discord webhook for problems |
| `INVOICE_SHEET_ID`, `CALENDAR_ID`, `CRM_BACKEND`, `HUBSPOT_PRIVATE_APP_TOKEN` | as needed |

`ENVIRONMENT=prod` makes cookies HTTPS-only and refuses to start with the example secrets.

`backend/config/known_senders.yaml` is part of the image, so commit your changes to it before
you deploy.

## 3. Create the dashboard

1. Import the repository in Vercel and set the root directory to `frontend`.
2. Set `API_INTERNAL_URL` to the public HTTPS address of the api, without a slash at the end.
3. Deploy. The address is fixed at build time, so deploy again if it changes.

The browser only talks to the Vercel domain, which forwards `/api/*`. The session cookie
therefore stays first-party and you can leave `CORS_ORIGINS` alone.

To host the dashboard with Docker instead, build `frontend/Dockerfile` with
`--build-arg API_INTERNAL_URL=https://your-api`.

## 4. Go live in steps

1. Open the dashboard and sign in. Settings should show mock executors and automatic actions off.
2. With `GOOGLE_TOKEN_JSON` set, new mail should appear under Emails within a minute or two.
3. Review for a few days in mock mode. Nothing outside MailPilot changes.
4. Set `EXECUTOR_MODE=live`. Every action still waits for you.
5. When the proposals look right, set `AUTO_EXECUTE_ENABLED=true`.

## Operations

- **Alerts**: the dashboard shows a banner when the worker is silent, Gmail cannot be read, or
  emails or actions failed. With `ALERT_WEBHOOK_URL` set, the worker also posts these there, at
  most once per hour for each kind of problem.
- **Dead worker**: a stopped worker cannot report itself. Point an uptime monitor at
  `/api/health/worker` on the dashboard's address. It answers 503 when the worker or beat has
  been silent for `ALERT_AFTER_MINUTES`.
- **Kill switch**: `AUTO_EXECUTE_ENABLED=false`, then restart the api and worker.
- **Updates**: migrations run when the api starts. Back up the database first.
- **Google token stops working**: the worker logs `Gmail poll failed`. Run `make google-auth`
  again and replace `GOOGLE_TOKEN_JSON`.
- **Lost work**: a sweep runs every minute. It re-queues tasks lost in a Redis restart and marks
  actions stuck for 15 minutes as failed, so you can retry them.
- **Login limit behind a proxy**: all visitors share one limit. See [security.md](security.md).
