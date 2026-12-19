"""Classification + extraction: one LLM call, schema validation, one retry, evidence check."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import ValidationError

from app.config import Settings
from app.db.enums import Category, LLMPurpose
from app.llm.calls import LLMCallRecord
from app.llm.prompts import load_prompt
from app.llm.provider import LLMError, LLMInvalidOutputError, LLMProvider, LLMRequest
from app.parsing.truncate import truncate_text
from app.schemas.classification import (
    WIRE_JSON_SCHEMA,
    LLMClassificationOutput,
    to_classification,
)
from app.schemas.extraction import ClassificationResult
from app.security.evidence_check import EvidenceFailure, check_evidence

logger = logging.getLogger(__name__)

_DELIMITER_TAGS = re.compile(
    r"<\s*(/?)\s*(email_content|email_metadata|attachment_text|"
    r"validation_error)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ClassifierInput:
    """What the classifier sees: verified headers, newest message, attachment text."""

    from_address: str
    from_name: str | None
    subject: str
    received_at: datetime
    body: str
    attachment_text: str = ""


@dataclass
class ClassifyOutcome:
    """Result of `classify_email`. `result` is None when classification failed."""

    result: ClassificationResult | None
    prompt_version: str
    model: str
    source_text: str
    truncated: bool
    calls: list[LLMCallRecord] = field(default_factory=list)
    evidence_failures: list[EvidenceFailure] = field(default_factory=list)
    error: str | None = None


def _neutralize(text: str) -> str:
    """Stop email text from closing or opening our delimiter tags."""
    return _DELIMITER_TAGS.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}", text)


def render_email_block(inp: ClassifierInput, max_chars: int) -> tuple[str, bool]:
    """Render the delimited, size-bounded email block sent to the model."""
    body, attachment = inp.body, inp.attachment_text
    truncated = False
    if len(body) + len(attachment) > max_chars:
        attachment_budget = max(max_chars - len(body), int(max_chars * 0.4)) if attachment else 0
        attachment, cut_a = truncate_text(attachment, attachment_budget)
        body, cut_b = truncate_text(body, max_chars - len(attachment))
        truncated = cut_a or cut_b
    sender = f"{inp.from_name} <{inp.from_address}>" if inp.from_name else inp.from_address
    parts = [
        "<email_metadata>",
        f"From: {_neutralize(sender)}",
        f"Subject: {_neutralize(inp.subject)}",
        f"Received: {inp.received_at.isoformat()}",
        "</email_metadata>",
        "<email_content>",
        _neutralize(body),
        "</email_content>",
    ]
    if attachment.strip():
        parts += ["<attachment_text>", _neutralize(attachment), "</attachment_text>"]
    return "\n".join(parts), truncated


def _parse(text: str, default_tz: str, required: Category | None) -> ClassificationResult:
    output = LLMClassificationOutput.model_validate(json.loads(text))
    if required and output.category is not required:
        raise ValueError(f"category must be {required.value}, as decided by the reviewer")
    return to_classification(output, default_tz)


def _reviewer_note(category: Category) -> str:
    return (
        "\n\n# Reviewer decision\n\nA person at MailPilot has read this email and decided its "
        f"category is `{category.value}`. Return that category and extract its fields."
    )


def _retry_prompt(email_block: str, error: str) -> str:
    return (
        f"{email_block}\n\n<validation_error>\nYour previous response failed validation:\n"
        f"{_neutralize(error)}\nReturn a corrected JSON object only.\n</validation_error>"
    )


def classify_email(
    provider: LLMProvider,
    inp: ClassifierInput,
    settings: Settings,
    *,
    model: str | None = None,
    prompt_version: str | None = None,
    reviewer_category: Category | None = None,
) -> ClassifyOutcome:
    """Classify and extract. Retries once on a schema error, then gives up.

    The returned result has already passed the evidence check (failing fields are
    nulled). Every provider call is returned in `calls` for persistence.
    `reviewer_category` is a human decision the model has to follow.
    """
    version = prompt_version or settings.classify_prompt_version
    model_name = model or settings.classify_model_for(provider.name)
    system = load_prompt("classify", version)
    if reviewer_category:
        system += _reviewer_note(reviewer_category)
    email_block, truncated = render_email_block(inp, settings.max_input_chars)
    outcome = ClassifyOutcome(
        result=None,
        prompt_version=version,
        model=model_name,
        source_text=email_block,
        truncated=truncated,
    )

    user = email_block
    for attempt in (1, 2):
        request = LLMRequest(
            purpose=LLMPurpose.CLASSIFY,
            model=model_name,
            system=system,
            user=user,
            max_tokens=settings.llm_classify_max_tokens,
            effort=settings.llm_classify_effort,
            json_schema=WIRE_JSON_SCHEMA,
        )
        started = time.perf_counter()
        try:
            response = provider.complete(request)
        except LLMError as exc:
            outcome.calls.append(
                LLMCallRecord.failure(
                    purpose=LLMPurpose.CLASSIFY,
                    provider=provider.name,
                    model=model_name,
                    prompt_version=version,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    error=str(exc),
                )
            )
            outcome.error = f"LLM call failed: {exc}"
            if isinstance(exc, LLMInvalidOutputError):
                user = _retry_prompt(email_block, "the output did not match the JSON schema")
                continue
            return outcome
        outcome.model = response.model
        try:
            result = _parse(response.text, settings.default_timezone, reviewer_category)
        except (ValidationError, ValueError) as exc:
            # json.JSONDecodeError is a ValueError subclass.
            error = str(exc)[:1000]
            outcome.calls.append(
                LLMCallRecord.from_response(
                    response,
                    purpose=LLMPurpose.CLASSIFY,
                    provider=provider.name,
                    prompt_version=version,
                    success=False,
                    error=f"schema validation: {error}",
                )
            )
            logger.warning("classification attempt %d failed validation", attempt)
            outcome.error = f"schema validation failed after retry: {error}"
            user = _retry_prompt(email_block, error)
            continue
        outcome.calls.append(
            LLMCallRecord.from_response(
                response,
                purpose=LLMPurpose.CLASSIFY,
                provider=provider.name,
                prompt_version=version,
            )
        )
        checked, failures = check_evidence(result, email_block, settings.default_timezone)
        outcome.result, outcome.evidence_failures, outcome.error = checked, failures, None
        return outcome
    return outcome
