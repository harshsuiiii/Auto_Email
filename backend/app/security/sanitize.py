"""Text-level sanitization: strip invisible / control characters that can hide instructions."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Zero-width and formatting characters commonly used to hide or split text.
_INVISIBLE = {
    "\u00ad",  # soft hyphen
    "\u034f",  # combining grapheme joiner
    "\u061c",  # arabic letter mark
    "\u115f",
    "\u1160",
    "\u17b4",
    "\u17b5",
    "\u180e",  # mongolian vowel separator
    "\u200b",  # zero width space
    "\u200c",  # zero width non-joiner
    "\u200d",  # zero width joiner
    "\u200e",  # left-to-right mark
    "\u200f",  # right-to-left mark
    "\u2028",  # line separator (normalised to newline below)
    "\u2029",  # paragraph separator (normalised to newline below)
    "\u202a",
    "\u202b",
    "\u202c",
    "\u202d",
    "\u202e",  # bidi embedding/override controls
    "\u2060",
    "\u2061",
    "\u2062",
    "\u2063",
    "\u2064",  # word joiner, invisible operators
    "\u2066",
    "\u2067",
    "\u2068",
    "\u2069",  # bidi isolates
    "\u3164",  # hangul filler
    "\ufeff",  # zero width no-break space / BOM
    "\uffa0",
}
_BIDI_CONTROLS = {
    "\u202a",
    "\u202b",
    "\u202c",
    "\u202d",
    "\u202e",
    "\u2066",
    "\u2067",
    "\u2068",
    "\u2069",
}
# Unicode "tag" block, used for invisible ASCII smuggling.
_TAG_RANGE = range(0xE0000, 0xE0080)
_VARIATION_SELECTORS = range(0xFE00, 0xFE10)
_MULTI_BLANK = re.compile(r"\n[ \t]*\n(?:[ \t]*\n)+")
_TRAILING_SPACE = re.compile(r"[ \t]+\n")


@dataclass(frozen=True)
class TextSanitization:
    """Result of sanitizing a piece of text."""

    text: str
    invisible_removed: int
    bidi_controls: int
    tag_characters: int


def sanitize_text(raw: str) -> TextSanitization:
    """Remove invisible characters and control codes, normalise whitespace.

    Keeps newlines and tabs; removes other C0/C1 control characters, zero-width
    characters, bidi overrides and Unicode tag characters (counted, so the
    injection heuristics can flag them).
    """
    invisible = bidi = tags = 0
    out: list[str] = []
    for ch in raw.replace("\r\n", "\n").replace("\r", "\n"):
        code = ord(ch)
        if ch in ("\u2028", "\u2029"):
            out.append("\n")
            continue
        if ch in _INVISIBLE:
            invisible += 1
            bidi += ch in _BIDI_CONTROLS
            continue
        if code in _TAG_RANGE:
            tags += 1
            invisible += 1
            continue
        if code in _VARIATION_SELECTORS:
            invisible += 1
            continue
        if ch not in ("\n", "\t") and unicodedata.category(ch) == "Cc":
            invisible += 1
            continue
        if ch == "\u00a0":
            out.append(" ")
            continue
        out.append(ch)
    text = "".join(out)
    text = _TRAILING_SPACE.sub("\n", text)
    text = _MULTI_BLANK.sub("\n\n", text)
    return TextSanitization(
        text=text.strip(), invisible_removed=invisible, bidi_controls=bidi, tag_characters=tags
    )


def normalize_whitespace(text: str) -> str:
    """Collapse all whitespace runs to single spaces (used for evidence matching)."""
    return " ".join(unicodedata.normalize("NFKC", text).split())
