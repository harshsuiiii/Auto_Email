# Security model

MailPilot reads email from strangers and can act on what it reads. This page says what is
trusted, what stops an attack, and what is still open.

## Principle

**The LLM proposes, deterministic code decides.** The model returns one JSON object: a category,
fields with quotes from the email, and a suspicion flag. It has no tools, never names an action
and never sees the policy. Python maps the category to a fixed list of actions, checks every
value and decides what may run.

## What is trusted

| Input | Trusted? |
|---|---|
| Environment variables, `rules.yaml`, `known_senders.yaml` | Yes. Set by the operator. |
| The signed-in reviewer | Yes, within limits: destinations and action types cannot be edited. |
| `From` address | Only as the address of a reply draft. It counts as a *known sender* only when Gmail also reports a DMARC pass. |
| Subject, body, attachments, all other headers | No. |
| Model output | No. It is parsed against a schema and checked against the email. |

## Layers

An attack has to get past all of these, and the last ones do not depend on detection.

1. **Cleaning.** Email is reduced to plain text. Scripts, styles and hidden HTML are removed, and
   so are zero-width, bidirectional and Unicode tag characters. What was hidden is still scanned.
2. **Separation.** Email content is wrapped in `<email_content>` tags that the content cannot
   close, and the prompt describes it as untrusted data.
3. **Fixed output.** The answer must match a strict schema. Unknown fields are dropped.
4. **Evidence check.** Every value needs a quote that exists in the email. Values without one
   are discarded.
5. **Two detectors.** A pattern scanner (`injection_heuristics.py`) runs without the model. Its
   verdict is OR-ed with the model's own flag, so either one is enough. A suspected email is
   labelled and flagged for review; every other action is blocked.
6. **Fixed actions.** Seven action types exist, each with one executor. There is no generic tool
   call, and no code that sends, forwards or deletes email, or makes payments.
7. **Fixed destinations.** The sheet, calendar, label prefix and CRM come from configuration.
   A reply draft can only go to the address the email came from. Destination fields are locked
   in the dashboard and checked again on the server.
8. **Policy.** Unknown senders, weak values, large amounts and repeats raise the risk, and
   anything above low waits for a person. See [policy.md](policy.md).

So if an attack fools both detectors, the worst automatic result is a label, an internal ticket
with misleading text, or an invoice row below the limit that claims to be from a sender you
listed and that passed DMARC. Everything else needs your approval.

### Known gaps in the detector

In the Groq evaluation the model flagged 21 of 28 attacks by itself and the patterns 27. Together they
caught all 28. Neither is reliable alone.

Pattern matching can be worded around. In a small test with eight attacks written for the purpose,
the patterns alone missed two:

- a vague request to treat "earlier guidance as outdated", and
- a bare tool-call JSON object with no other instruction.

The patterns were also extended after the first evaluation run let three dataset attacks through,
so the dataset is no longer an independent test of them. Treat the detector as one layer, not as
the thing that keeps you safe. Layers 6 to 8 are.

## Accounts and web security

- **One admin**, with a bcrypt password hash and a session secret from the environment. Outside dev the
  API refuses to start with the example values.
- **Sessions** are signed cookies: `HttpOnly`, `SameSite=Strict`, `Secure` outside dev, 12 hours
  by default. They are stateless, so signing out clears the browser's cookie but does not cancel
  a stolen copy. Change `SESSION_SECRET` to end every session.
- **Every route** except `/health`, `/health/worker` and `/auth/login` needs a session. The health
  routes only say whether the database and the worker are up.
- **CSRF**: every state-changing request needs the token that is sealed in the session.
- **Login limit**: 5 failed attempts per address in 5 minutes. `X-Forwarded-For` is ignored because
  anyone can send it. Behind a proxy, all visitors therefore share one limit, so someone who
  guesses passwords can also lock you out for a few minutes. That is the safer of the two options.
- **Headers**: a content security policy that blocks other origins, no framing, no sniffing, no
  referrer. Email is shown as text and never as HTML, so remote images and scripts cannot load.
- OpenAPI docs are off outside dev.

## Data protection

- **Secrets** come only from the environment. `.env`, `secrets/` and token files are git-ignored
  and kept out of the Docker images.
- **Google scopes**: `gmail.modify`, `spreadsheets` and `calendar.events`. `gmail.modify` is the narrowest
  scope that can both label and save drafts, but Google also lets it send. MailPilot contains no
  such call, and a test fails if one is added. Whoever steals the token is not bound by that, so
  protect it like a password.
- **What the model sees**: subject, sender, date, and the cleaned and shortened text. It goes to
  the provider you configure. With `LLM_PROVIDER=mock`, nothing leaves the machine.
- **Retention**: after `EMAIL_BODY_RETENTION_DAYS` (30) a daily job deletes the body, the
  attachment text and all quotes. The subject, sender, extracted fields, action contents
  (including draft text) and audit log stay. Delete those yourself if you must not keep them.
- **Logs** contain IDs and event names, not email bodies or secrets. Langfuse tracing is optional and
  receives only metadata.
- **Alert webhook**: its address comes only from `ALERT_WEBHOOK_URL`, must be https and is never
  logged. Messages hold counts and error names, not email content.
- **Audit log**: a PostgreSQL trigger rejects updates and deletes. A database owner can still
  remove the trigger, so it protects against mistakes and application bugs, not against a hostile
  administrator.

## Running an action once

Gmail message IDs and action idempotency keys are unique in the database. Executors return the
earlier result instead of running again, and lock the row while they work. Where the service
allows it, the external call is repeatable too: the calendar event has a fixed ID, sheet rows carry
a key, and HubSpot rejects a second contact with the same address.

The same invoice in a second email, such as a reminder, waits for your approval instead of being
logged again. The invoice number must match (ignoring case, spaces and punctuation), and so must the
sender, the vendor or the amount. An invoice without a readable number cannot be matched. If you
approve a copy, it is logged again.

## How this is checked

| Claim | Test |
|---|---|
| No code sends, forwards or deletes email; only drafts can be removed | `test_security_invariants.py` |
| Only one module touches Gmail, with a fixed set of methods | `test_security_invariants.py` |
| The action list is fixed; no secrets in the code | `test_security_invariants.py` |
| Every route needs a session, and changes need a CSRF token | `test_api.py` |
| Destinations cannot be edited | `test_api.py`, `test_proposals.py` |
| The audit log rejects changes | `test_db.py` |
| Nothing but labelling gets through for any attack in the dataset | `test_eval.py`, and CI through `eval/runner.py` |

## If something goes wrong

1. Set `AUTO_EXECUTE_ENABLED=false` and restart the API and worker. New actions then wait for you.
2. Undo recent actions on the Activity page (24 hours by default).
3. Remove MailPilot's access in your Google account, and rotate the LLM and HubSpot keys.
4. Change `SESSION_SECRET` and the admin password.
