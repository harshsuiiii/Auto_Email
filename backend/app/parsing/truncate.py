"""Bound the size of the text sent to the LLM."""

from __future__ import annotations

TRUNCATION_MARKER = "\n[... TRUNCATED: {omitted} characters omitted by MailPilot ...]\n"


def truncate_text(text: str, max_chars: int) -> tuple[str, bool]:
    """Truncate to at most `max_chars` (marker included), keeping head and tail.

    Most of the budget goes to the beginning (where the request usually is); a
    smaller tail keeps signatures and totals at the end of invoices. Returns the
    text and whether it was truncated.
    """
    if len(text) <= max_chars:
        return text, False
    marker_room = len(TRUNCATION_MARKER.format(omitted=len(text)))
    budget = max(max_chars - marker_room, 0)
    head = int(budget * 0.8)
    tail = budget - head
    omitted = len(text) - head - tail
    marker = TRUNCATION_MARKER.format(omitted=omitted)
    tail_text = text[len(text) - tail :] if tail else ""
    return text[:head] + marker + tail_text, True
