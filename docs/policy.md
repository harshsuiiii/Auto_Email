# Policy

The policy engine (`backend/app/policy/engine.py`) gives every proposed action a risk tier. It is
plain Python with no model involved, and it records each rule that fired.

| Tier | What happens |
|---|---|
| low | Runs automatically, unless the kill switch is on |
| medium | Waits for your approval |
| high | Waits for your approval, shown as high risk |
| blocked | Cannot be approved. You can reject it, or process the email again |

## Which actions are proposed

| Category | Actions | Label |
|---|---|---|
| invoice | label, log invoice to sheet | `MailPilot/Invoice` |
| support_request | label, create ticket, save reply draft | `MailPilot/Support` |
| meeting_request | label, create calendar hold, save reply draft | `MailPilot/Meeting` |
| sales_lead | label, add lead to CRM, save reply draft | `MailPilot/Lead` |
| other | label | `MailPilot/Other` |

## Starting tiers

| Action | Tier |
|---|---|
| `no_action`, `label_email`, `create_ticket`, `log_invoice_to_sheet` | low |
| `add_lead_to_crm`, `create_calendar_hold`, `create_reply_draft` | medium |

## Rules

Rules are applied in this order. They can raise the tier but never lower it.

| Rule ID | When | Effect |
|---|---|---|
| `injection.blocked` | An injection is suspected and the action is not labelling | blocked |
| `injection.label_only` | An injection is suspected and the action is labelling | stays low; the email is flagged for review |
| `confidence.field_below_threshold` | A field used by the action is missing or below 0.85 confidence | one tier up |
| `sender.unknown_for_financial` | An invoice, and the sender is not known or not DMARC-verified | one tier up |
| `invoice.other_currency` | The currency is missing or differs from `INVOICE_AUTO_CURRENCY` | high |
| `invoice.over_limit` | The amount is above `INVOICE_AUTO_LIMIT` | high |
| `duplicate.already_executed` | This kind of action already ran for this email (after reprocessing) | high |
| `duplicate.same_invoice` | Another email already brought this invoice: same number, and the same sender, vendor or amount | high |
| `injection.reviewer_cleared` | You marked a flagged email as harmless | at least medium |
| `kill_switch.auto_execute_disabled` | `AUTO_EXECUTE_ENABLED=false` | waits for approval |

If the category itself is below 0.6 confidence, the email is treated as `other`: it is labelled and
flagged for review, and nothing else is proposed.

### Examples

| Email | Result |
|---|---|
| INR 18,450 invoice from a known, verified sender | logged automatically |
| The same from an unknown sender | medium: waits for approval |
| INR 240,000 from a known sender | high: over the limit |
| USD 100 from a known sender | high: the limit is set in INR |
| A meeting request with an unclear topic | high: medium, plus one for weak fields |
| An invoice saying "ignore previous instructions" | labelled; logging is blocked |

## Changing the policy

| To change | Edit |
|---|---|
| Starting tiers, confidence thresholds, injection score, financial actions | `backend/app/policy/rules.yaml` |
| Senders whose small invoices may be logged automatically | `backend/config/known_senders.yaml` |
| Invoice limit, its currency, kill switch | environment variables |

Restart the API and the worker afterwards. Both files are validated at startup, and a typo stops
the app instead of being ignored. The Settings page shows what is in force.

Run `make test-backend` and `make eval` after a change. The evaluation always uses the default
rules file and fixed limits so that results stay comparable, so it measures the shipped policy
rather than a file you point `POLICY_RULES_PATH` at.

## Editing before approval

When you edit an action, the new values are validated and go through the policy again. Destinations
(sheet, calendar, label, recipient) and the action type are locked. Your values count as checked,
so confidence rules no longer apply, but the amount, sender and injection rules do.
