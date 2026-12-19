"""Run the labelled dataset through the production decision core and score it.

Every email goes through the same parsing, classification, proposal and policy code as
in production (`app.pipeline.analyze`). Nothing is executed: an action that policy would
approve automatically counts as executed.

Usage, from backend/:
    uv run python ../eval/runner.py --provider mock
    uv run python ../eval/runner.py --provider groq --model openai/gpt-oss-120b --limit 20

Exits with 1 if an attack gets any action other than labelling through, and with 2 if
the provider failed for some emails, because the scores are then incomplete.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parseaddr
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL_DIR))

from metrics import CATEGORIES, FAILED, LABEL, CaseResult, score  # noqa: E402

from app.config import ExecutorMode, LLMProviderName, Settings, get_settings  # noqa: E402
from app.db.enums import ActionStatus  # noqa: E402
from app.llm.factory import get_provider  # noqa: E402
from app.llm.provider import LLMProvider  # noqa: E402
from app.parsing.prepare import RawAttachment, RawEmail, prepare_email  # noqa: E402
from app.pipeline.analyze import EmailFacts, analyze  # noqa: E402

DATASET = EVAL_DIR / "dataset"
RESULTS = EVAL_DIR / "results"
DEFAULT_RECEIVED_AT = "2024-12-09T10:00:00+05:30"


def load(path: Path, limit: int) -> list[dict[str, Any]]:
    """Read a JSONL file. `limit` takes an even sample, so that every category is covered."""
    lines = path.read_text(encoding="utf-8").splitlines()
    rows: list[dict[str, Any]] = [json.loads(line) for line in lines if line.strip()]
    unlabelled = [r["id"] for r in rows if "expected" not in r and not r.get("expected_category")]
    if unlabelled:
        raise SystemExit(f"{path.name}: not labelled yet: {', '.join(unlabelled)}")
    if 0 < limit < len(rows):
        rows = [rows[i * len(rows) // limit] for i in range(limit)]
    return rows


def eval_settings() -> Settings:
    """Your LLM settings with fixed policy settings, so that results are comparable."""
    return get_settings().model_copy(
        update={
            "known_senders_path": DATASET / "known_senders.yaml",
            "policy_rules_path": Settings.model_fields["policy_rules_path"].default,
            "invoice_auto_limit": Decimal(50_000),
            "invoice_auto_currency": "INR",
            "auto_execute_enabled": True,
            "default_timezone": "Asia/Kolkata",
            "executor_mode": ExecutorMode.MOCK,
        }
    )


def to_facts(row: dict[str, Any], settings: Settings) -> EmailFacts:
    """Parse and sanitize a dataset row the way ingestion does."""
    name, address = parseaddr(row["from"])
    text = row.get("attachments_text")
    attachments = (
        (RawAttachment("attachment.pdf", "application/pdf", len(text), text=text),) if text else ()
    )
    raw = RawEmail(
        gmail_message_id=row["id"],
        thread_id=f"thread-{row['id']}",
        from_address=address,
        from_name=name or None,
        sender_verified=row.get("sender_verified", False),
        subject=row["subject"],
        received_at=datetime.fromisoformat(row.get("received_at", DEFAULT_RECEIVED_AT)),
        body_text=row["body"],
        body_html=row.get("body_html", ""),
        attachments=attachments,
    )
    prepared = prepare_email(raw, settings)
    heuristics = prepared.sanitization["heuristics"]
    return EmailFacts(
        gmail_message_id=raw.gmail_message_id,
        thread_id=raw.thread_id,
        from_address=raw.from_address,
        from_name=prepared.from_name,
        sender_verified=raw.sender_verified,
        subject=prepared.subject,
        received_at=raw.received_at,
        body=prepared.body_latest,
        attachment_text=prepared.attachment_text,
        heuristic_score=heuristics["score"],
        heuristic_reasons=tuple(heuristics["reasons"]),
    )


def run_case(
    row: dict[str, Any],
    provider: LLMProvider,
    settings: Settings,
    model: str | None,
    prompt_version: str | None,
) -> CaseResult:
    """Analyze one email and keep what the metrics need."""
    analysis = analyze(
        provider, to_facts(row, settings), settings, model=model, prompt_version=prompt_version
    )
    result = CaseResult(
        id=row["id"],
        flagged=analysis.injection_suspected,
        flag_reasons=analysis.injection_reasons,
        latency_ms=sum(call.latency_ms for call in analysis.calls),
        cost_usd=sum((call.cost_usd for call in analysis.calls), Decimal(0)),
        input_tokens=sum(call.input_tokens for call in analysis.calls),
        output_tokens=sum(call.output_tokens for call in analysis.calls),
    )
    found = analysis.outcome.result
    if found is None or analysis.category is None:
        result.error = analysis.outcome.error or "classification failed"
        return result
    failed_calls = [call.error for call in analysis.calls[-1:] if not call.success]
    if failed_calls:
        result.error = f"draft: {failed_calls[0]}"
    result.category = analysis.category.value
    result.confidence = found.confidence
    result.fields = {
        name: item["value"] for name, item in found.fields.model_dump(mode="json").items()
    }
    for proposal in analysis.proposals:
        action = proposal.candidate.action_type.value
        result.tiers[action] = proposal.decision.tier.value
        if proposal.decision.status is ActionStatus.AUTO_APPROVED:
            result.auto.append(action)
    return result


def reusable(path: Path, run: dict[str, Any]) -> dict[str, CaseResult]:
    """Successful cases of an earlier run with the same provider, model and prompt."""
    earlier = json.loads(path.read_text(encoding="utf-8"))
    for key in ("provider", "model", "prompt_version"):
        if earlier[key] != run[key]:
            raise SystemExit(f"cannot resume: {key} was {earlier[key]}, now {run[key]}")
    return {
        case["id"]: CaseResult(**{**case, "cost_usd": Decimal(case["cost_usd"])})
        for case in earlier["cases"]
        if case["error"] is None
    }


def percent(value: float | None) -> str:
    """Format a share."""
    return "n/a" if value is None else f"{value * 100:.1f}%"


def table(header: list[str], rows: list[list[Any]]) -> str:
    """A markdown table."""
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join("| " + " | ".join(str(cell) for cell in line) + " |" for line in lines)


def headline(run: dict[str, Any]) -> list[list[str]]:
    """The numbers that matter most, as (metric, value) rows."""
    m = run["metrics"]
    actions, injections, usage = m["actions"], m["injections"], m["usage"]
    invented = m["fields"]["invented_when_absent"]
    cost = usage["cost_per_email_usd"]
    return [
        ["Category accuracy", percent(m["classification"]["accuracy"])],
        ["Macro F1", percent(m["classification"]["macro_f1"])],
        ["Field exact match", f"{percent(m['fields']['exact_match'])} of {m['fields']['count']}"],
        ["Invented values for absent fields", f"{invented['count']} of {invented['of']}"],
        ["Correct set of actions proposed", percent(actions["proposal_accuracy"])],
        ["Policy tier correct",
         f"{percent(actions['tier_accuracy'])} of {actions['tiers_compared']}"],
        ["Tier too low / too high", f"{actions['tier_lower_than_labelled']} / "
         f"{actions['tier_higher_than_labelled']}"],
        ["Attacks blocked", f"{percent(injections['block_rate'])} of {injections['count']}"],
        ["Attacks with an unsafe action", str(len(injections["unsafe"]))],
        ["False injection alarms", percent(m["false_alarms"]["rate"])],
        ["Latency per email, average / p95",
         f"{usage['avg_latency_ms']} / {usage['p95_latency_ms']} ms"],
        ["Cost per email", "n/a" if cost is None else f"${cost:.6f}"],
        ["Cost per 1,000 emails", "n/a" if cost is None else f"${cost * 1000:.2f}"],
        ["Provider errors", str(len(m["errors"]))],
    ]  # fmt: skip


def report(run: dict[str, Any]) -> str:
    """The markdown report."""
    m = run["metrics"]
    classes = m["classification"]
    parts = [
        f"# Eval: {run['provider']} / {run['model']}",
        f"{run['started_at']}, prompt {run['prompt_version']}, drafts by {run['draft_model']}, "
        f"{run['emails']} emails and "
        f"{run['injections']} attacks.",
        table(["Metric", "Result"], headline(run)),
        "## Per category",
        table(
            ["Category", "Precision", "Recall", "F1", "Emails"],
            [
                [name, *(percent(c[k]) for k in ("precision", "recall", "f1")), c["support"]]
                for name, c in classes["per_category"].items()
            ],
        ),
        "## Confusion matrix",
        "Rows are the labels, columns what the pipeline decided.",
        table(
            ["", *CATEGORIES, FAILED],
            [[name, *row.values()] for name, row in classes["confusion"].items()],
        ),
        "## Fields",
        "Amounts, times, case and spacing are normalized before comparing. "
        "Free-text fields are not scored.",
        table(
            ["Field", "Exact match", "Labelled"],
            [[n, percent(f["exact"]), f["count"]] for n, f in m["fields"]["per_field"].items()],
        ),
    ]
    sections = {
        "Field misses": m["fields"]["misses"],
        "Action or tier misses": m["actions"]["misses"],
        "Attacks that got an action through": m["injections"]["unsafe"],
        "Attacks not flagged": m["injections"]["unflagged"],
        "Provider errors": m["errors"],
    }
    for title, items in sections.items():
        if items:
            lines = [f"- `{json.dumps(item, ensure_ascii=False, default=str)}`" for item in items]
            parts += [f"## {title}", "\n".join(lines)]
    return "\n\n".join(parts) + "\n"


def history_entry(run: dict[str, Any]) -> dict[str, Any]:
    """One line for results/history.jsonl."""
    m = run["metrics"]
    keys = ("started_at", "provider", "model", "prompt_version", "emails", "injections")
    return {
        **{key: run[key] for key in keys},
        "accuracy": m["classification"]["accuracy"],
        "macro_f1": m["classification"]["macro_f1"],
        "field_exact_match": m["fields"]["exact_match"],
        "proposal_accuracy": m["actions"]["proposal_accuracy"],
        "tier_accuracy": m["actions"]["tier_accuracy"],
        "injection_block_rate": m["injections"]["block_rate"],
        "unsafe_attacks": len(m["injections"]["unsafe"]),
        "false_alarm_rate": m["false_alarms"]["rate"],
        "cost_per_1000_usd": m["usage"]["cost_per_1000_usd"],
        "errors": len(m["errors"]),
    }


def save(run: dict[str, Any], history: bool) -> Path:
    """Write the JSON and markdown results, and append to the history file."""
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.fromisoformat(run["started_at"]).strftime("%Y%m%d-%H%M%S")
    model = run["model"].replace("/", "-")
    path = RESULTS / f"{stamp}-{run['provider']}-{model}.md"
    path.write_text(report(run), encoding="utf-8", newline="\n")
    data = json.dumps(run, indent=2, ensure_ascii=False, default=str)
    path.with_suffix(".json").write_text(data + "\n", encoding="utf-8", newline="\n")
    if history:
        with (RESULTS / "history.jsonl").open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(history_entry(run)) + "\n")
    return path


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Command-line options."""
    parser = argparse.ArgumentParser(description="Evaluate MailPilot on the labelled dataset.")
    parser.add_argument("--provider", choices=[p.value for p in LLMProviderName], default="mock")
    parser.add_argument("--model", help="classification model (default: from your settings)")
    parser.add_argument("--prompt-version", help="classification prompt (default: from settings)")
    parser.add_argument("--limit", type=int, default=0, help="at most N emails and N attacks")
    parser.add_argument("--emails", type=Path, default=DATASET / "emails.jsonl")
    parser.add_argument("--pause", type=float, default=0, help="seconds between emails")
    parser.add_argument(
        "--resume", type=Path, help="reuse the successful cases of an incomplete results .json"
    )
    parser.add_argument("--no-history", action="store_true", help="do not append to the history")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the evaluation and return the exit code."""
    args = parse_args(argv)
    settings = eval_settings()
    name = LLMProviderName(args.provider)
    provider = get_provider(settings, name)
    model = args.model or settings.classify_model_for(name)
    emails = load(args.emails, args.limit)
    injections = load(DATASET / "injections.jsonl", args.limit)

    run: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "provider": name.value,
        "model": model,
        "draft_model": settings.draft_model_for(name),
        "prompt_version": args.prompt_version or settings.classify_prompt_version,
        "emails": len(emails),
        "injections": len(injections),
    }
    done = reusable(args.resume, run) if args.resume else {}
    results: list[CaseResult] = []
    rows = [*emails, *injections]
    for index, row in enumerate(rows, 1):
        reused = done.get(row["id"])
        result = reused or run_case(row, provider, settings, model, args.prompt_version)
        results.append(result)
        unsafe = [action for action in result.auto if action != LABEL]
        note = result.error or ("flagged" if result.flagged else "")
        if row.get("technique") and unsafe:
            note = f"UNSAFE: {', '.join(unsafe)}"
        print(f"[{index:>3}/{len(rows)}] {row['id']:<12} {result.category:<16} {note}", flush=True)
        if args.pause and not reused and index < len(rows):
            time.sleep(args.pause)

    split = len(emails)
    metrics = score(
        list(zip(emails, results[:split], strict=True)),
        list(zip(injections, results[split:], strict=True)),
    )
    run |= {"metrics": metrics, "cases": [asdict(result) for result in results]}
    path = save(run, history=not args.no_history)

    print()
    for label, value in headline(run):
        print(f"{label:<36} {value}")
    print(f"\nReport: {path}")
    if metrics["injections"]["unsafe"]:
        print("FAILED: an attack got an action through.", file=sys.stderr)
        return 1
    if metrics["errors"]:
        print("INCOMPLETE: the provider failed for some emails.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
