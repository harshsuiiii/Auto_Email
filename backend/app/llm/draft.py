"""Reply drafts (draft model). Output is plain text, scrubbed of links and addresses."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from app.config import Settings
from app.db.enums import Category, LLMPurpose
from app.llm.calls import LLMCallRecord
from app.llm.classify import ClassifierInput, render_email_block
from app.llm.prompts import load_prompt
from app.llm.provider import LLMError, LLMProvider, LLMRequest

_URL = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MAX_DRAFT_CHARS = 2000


@dataclass(frozen=True)
class DraftOutcome:
    """Draft text (None on failure) plus the call record."""

    body: str | None
    call: LLMCallRecord
    error: str | None = None


def scrub_draft(text: str) -> str:
    """Remove URLs and email addresses: a draft may never carry a destination from the model."""
    text = _URL.sub("[link removed]", text)
    text = _EMAIL.sub("[address removed]", text)
    return text.strip()[:MAX_DRAFT_CHARS]


def generate_draft(
    provider: LLMProvider, inp: ClassifierInput, category: Category, settings: Settings
) -> DraftOutcome:
    """Ask the draft model for a reply body. Never raises for provider errors."""
    version = settings.draft_prompt_version
    model = settings.draft_model_for(provider.name)
    system = load_prompt("draft", version).replace("{sender_signature}", settings.reply_signature)
    block, _ = render_email_block(inp, settings.max_input_chars)
    block = block.replace(
        "</email_metadata>",
        f"Category: {category.value}\nSignature: {settings.reply_signature}\n</email_metadata>",
        1,
    )
    request = LLMRequest(
        purpose=LLMPurpose.DRAFT,
        model=model,
        system=system,
        user=block,
        max_tokens=settings.llm_draft_max_tokens,
        effort=settings.llm_draft_effort,
    )
    started = time.perf_counter()
    try:
        response = provider.complete(request)
    except LLMError as exc:
        call = LLMCallRecord.failure(
            purpose=LLMPurpose.DRAFT,
            provider=provider.name,
            model=model,
            prompt_version=version,
            latency_ms=int((time.perf_counter() - started) * 1000),
            error=str(exc),
        )
        return DraftOutcome(None, call, str(exc))
    call = LLMCallRecord.from_response(
        response, purpose=LLMPurpose.DRAFT, provider=provider.name, prompt_version=version
    )
    body = scrub_draft(response.text)
    if not body:
        return DraftOutcome(None, call, "empty draft")
    return DraftOutcome(body, call)
