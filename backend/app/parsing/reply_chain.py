"""Separate the newest message from the quoted reply chain.

Forwarded content is *kept* (a forwarded invoice is the payload); quoted replies
(earlier messages in the conversation) are removed from the classification input.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_REPLY_HEADERS = [
    # Gmail / Apple Mail: "On Mon, 2 Dec 2024 at 10:15, Name <a@b.c> wrote:" (may wrap lines)
    re.compile(r"^\s*On\b.{0,200}?\bwrote:\s*$", re.IGNORECASE | re.MULTILINE | re.DOTALL),
    # Outlook
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(
        r"^\s*From:\s.+\n\s*(?:Sent|Date):\s.+\n(?:\s*To:\s.+\n)?(?:\s*(?:Cc|Subject):\s.+\n)*",
        re.IGNORECASE | re.MULTILINE,
    ),
    # Hindi / Hinglish clients sometimes localise the header
    re.compile(r"^\s*.{0,120}\bne likha:\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*_{10,}\s*$", re.MULTILINE),
]
_FORWARD_MARKERS = re.compile(
    r"^\s*(?:-{2,}\s*Forwarded message\s*-{2,}|Begin forwarded message:)",
    re.IGNORECASE | re.MULTILINE,
)
_QUOTE_LINE = re.compile(r"^\s*>")


@dataclass(frozen=True)
class SplitResult:
    """Newest message and the quoted history that followed it."""

    latest: str
    quoted: str

    @property
    def had_quoted(self) -> bool:
        """True when a quoted reply chain was removed."""
        return bool(self.quoted.strip())


def split_reply_chain(text: str) -> SplitResult:
    """Return the newest message and the quoted remainder.

    The earliest reply header (or the first block of `>`-quoted lines) marks the
    start of the quoted chain. Reply headers that appear *after* a forwarded
    message marker belong to the forwarded content and are kept.
    """
    forward = _FORWARD_MARKERS.search(text)
    forward_at = forward.start() if forward else len(text)

    cut = len(text)
    for pattern in _REPLY_HEADERS:
        match = pattern.search(text)
        if match and match.start() < forward_at:
            cut = min(cut, match.start())

    offset = 0
    for line in text.splitlines(keepends=True):
        if offset >= min(cut, forward_at):
            break
        if _QUOTE_LINE.match(line):
            cut = min(cut, offset)
            break
        offset += len(line)

    latest = text[:cut].rstrip()
    if not latest.strip():
        # Nothing above the chain (e.g. bottom-posting) — keep the whole text.
        return SplitResult(latest=text.strip(), quoted="")
    return SplitResult(latest=latest, quoted=text[cut:].strip())
