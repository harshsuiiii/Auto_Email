"""Evidence check: every extracted value must be grounded in the email text.

A field passes only if each evidence span is an exact (whitespace- and
case-normalised) substring of the text the model saw, and the value itself can
be recovered from that evidence (numbers parse, dates parse, names appear).
Failing fields are set to null with confidence 0.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from dateutil import parser as date_parser

from app.parsing.values import amounts_in, currencies_in, durations_in
from app.schemas.extraction import FIELD_KINDS, ClassificationResult, ExtractedField, FieldKind
from app.security.sanitize import normalize_whitespace

_SENTINEL = datetime(1900, 1, 1)
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_RELATIVE_DAYS = ("today", "tomorrow", "tonight", "kal", "aaj", "parso")
_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)


@dataclass(frozen=True)
class EvidenceFailure:
    """Why a field was rejected."""

    field: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        """JSON-safe representation."""
        return {"field": self.field, "reason": self.reason}


def _norm(text: str) -> str:
    return normalize_whitespace(text).casefold()


def _date_matches(value: date, spans: list[str]) -> bool:
    for span in spans:
        for dayfirst in (True, False):
            try:
                parsed = date_parser.parse(span, fuzzy=True, dayfirst=dayfirst, default=_SENTINEL)
            except (ValueError, OverflowError):
                continue
            same_day = (parsed.month, parsed.day) == (value.month, value.day)
            if same_day and (parsed.year == value.year or parsed.year == _SENTINEL.year):
                return True
    return False


def _time_patterns(moment: datetime) -> list[re.Pattern[str]]:
    hour, minute = moment.hour, moment.minute
    h12 = hour % 12 or 12
    meridiem = "am" if hour < 12 else "pm"
    mins = f"[:.]{minute:02d}" if minute else "(?:[:.]00)?"
    patterns = [
        rf"\b{h12}{mins}\s*{meridiem}\b",
        rf"\b{hour:02d}[:.]{minute:02d}\b",
        rf"\b{hour}[:.]{minute:02d}\b",
        rf"\b{h12}{mins}\s*(?:baje|o'clock)\b",
    ]
    if hour == 12 and minute == 0:
        patterns.append(r"\b(?:noon|midday)\b")
    return [re.compile(p, re.IGNORECASE) for p in patterns]


def _datetime_matches(moment: datetime, evidence: str, tz: ZoneInfo) -> bool:
    local = moment.astimezone(tz)
    text = evidence.casefold()
    has_time = any(p.search(text) for p in _time_patterns(local)) or any(
        p.search(text) for p in _time_patterns(moment)
    )
    if not has_time:
        return False
    day_tokens = {
        str(local.day),
        f"{local.day:02d}",
        _WEEKDAYS[local.weekday()],
        _WEEKDAYS[local.weekday()][:3],
        _MONTHS[local.month - 1][:3],
    }
    has_day = any(re.search(rf"\b{re.escape(tok)}", text) for tok in day_tokens)
    return has_day or any(word in text for word in _RELATIVE_DAYS)


def _check_field(
    kind: FieldKind, field: ExtractedField[Any], source: str, tz: ZoneInfo
) -> str | None:
    """Return a failure reason, or None if the field is grounded."""
    if not field.evidence:
        return "no evidence span provided"
    for span in field.evidence:
        if _norm(span) not in source:
            return f"evidence not found in email: {span[:60]!r}"
    evidence = " \n ".join(field.evidence)
    value: Any = field.value
    if kind is FieldKind.VERBATIM and _norm(str(value)) not in _norm(evidence):
        return "value does not appear in its evidence"
    if kind is FieldKind.AMOUNT and Decimal(value) not in amounts_in(evidence):
        return "amount not parseable from evidence"
    if kind is FieldKind.CURRENCY and str(value) not in currencies_in(evidence):
        return "currency not present in evidence"
    if kind is FieldKind.INTEGER_DURATION and int(value) not in durations_in(evidence):
        return "duration not parseable from evidence"
    if kind is FieldKind.DATE and not _date_matches(value, field.evidence):
        return "date not parseable from evidence"
    if kind is FieldKind.DATETIME_LIST:
        for moment in value:
            if not _datetime_matches(moment, evidence, tz):
                return f"time {moment.isoformat()} not parseable from evidence"
    if kind is FieldKind.ITEM_LIST:
        for item in value:
            if _norm(str(item)) not in source:
                return f"item not found in email: {str(item)[:60]!r}"
    return None


def check_evidence(
    result: ClassificationResult, source_text: str, default_tz: str
) -> tuple[ClassificationResult, list[EvidenceFailure]]:
    """Null out every field whose evidence does not hold up. Returns the new result and failures."""
    source = _norm(source_text)
    tz = ZoneInfo(default_tz)
    kinds = FIELD_KINDS[result.category]
    updates: dict[str, ExtractedField[Any]] = {}
    failures: list[EvidenceFailure] = []
    for name, kind in kinds.items():
        field: ExtractedField[Any] = getattr(result.fields, name)
        if not field.present:
            continue
        reason = _check_field(kind, field, source, tz)
        if reason:
            failures.append(EvidenceFailure(name, reason))
            updates[name] = type(field)(value=None, confidence=0.0, evidence=[])
    if not updates:
        return result, failures
    fields = result.fields.model_copy(update=updates)
    return result.model_copy(update={"fields": fields}), failures
