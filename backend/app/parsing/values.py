"""Parsers for values found in email text: amounts, currencies, durations, dates."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from dateutil import parser as date_parser

# 1,23,456.78 (Indian grouping), 123,456.78, 123456.78, 1.234,56 is not supported on purpose.
_AMOUNT = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\w])")
_LAKH = re.compile(r"(\d+(?:\.\d+)?)\s*(lakh|lac|lakhs|crore|cr|k)\b", re.IGNORECASE)
_MULTIPLIERS = {
    "lakh": 100_000,
    "lac": 100_000,
    "lakhs": 100_000,
    "crore": 10_000_000,
    "cr": 10_000_000,
    "k": 1_000,
}

CURRENCY_PATTERNS: dict[str, re.Pattern[str]] = {
    "INR": re.compile(r"\bINR\b|₹|\bRs\b\.?|\brupees?\b", re.IGNORECASE),
    "USD": re.compile(r"\bUSD\b|US\$|(?<![A-Za-z])\$"),
    "EUR": re.compile(r"\bEUR\b|€"),
    "GBP": re.compile(r"\bGBP\b|£"),
    "AED": re.compile(r"\bAED\b"),
    "SGD": re.compile(r"\bSGD\b|(?<![A-Za-z])S\$"),
    "AUD": re.compile(r"\bAUD\b|(?<![A-Za-z])A\$"),
    "CAD": re.compile(r"\bCAD\b|(?<![A-Za-z])C\$"),
    "JPY": re.compile(r"\bJPY\b|¥"),
}

_DURATION = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:-|\s)?\s*(minutes?|mins?|min|hours?|hrs?|hr|h)\b", re.IGNORECASE
)
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_HALF_HOUR = re.compile(r"\bhalf(?:\s+an)?[\s-]+hour\b", re.IGNORECASE)
_AN_HOUR = re.compile(r"\b(?:an|one)\s+hour\b", re.IGNORECASE)


def parse_decimal(raw: str) -> Decimal | None:
    """Parse a loosely formatted number ("1,23,456.00", "₹ 2,400", "5 lakh")."""
    lakh = _LAKH.search(raw)
    if lakh:
        multiplier = _MULTIPLIERS[lakh.group(2).lower()]
        return Decimal(lakh.group(1)) * multiplier
    match = _AMOUNT.search(raw)
    if not match:
        return None
    try:
        return Decimal(match.group(1).replace(",", ""))
    except InvalidOperation:
        return None


def amounts_in(text: str) -> list[Decimal]:
    """All numbers in `text`, including lakh/crore/k shorthand."""
    values = [Decimal(m.group(1).replace(",", "")) for m in _AMOUNT.finditer(text)]
    values += [Decimal(m.group(1)) * _MULTIPLIERS[m.group(2).lower()] for m in _LAKH.finditer(text)]
    return values


def currencies_in(text: str) -> set[str]:
    """ISO codes whose code or symbol appears in `text`."""
    return {code for code, pattern in CURRENCY_PATTERNS.items() if pattern.search(text)}


def durations_in(text: str) -> list[int]:
    """Durations in minutes mentioned in `text`."""
    minutes: list[int] = []
    for number, unit in _DURATION.findall(text):
        value = Decimal(number)
        minutes.append(int(value * 60) if unit.lower().startswith("h") else int(value))
    if _HALF_HOUR.search(text):
        minutes.append(30)
    if _AN_HOUR.search(text):
        minutes.append(60)
    return minutes


def parse_date_fuzzy(text: str, *, dayfirst: bool = True) -> date | None:
    """Best-effort date parse of a short span ("01 Dec 2024", "2024-12-01", "1/12/2024")."""
    iso = _ISO_DATE.search(text)
    if iso:
        try:
            return date.fromisoformat(iso.group(0))
        except ValueError:
            return None
    try:
        return date_parser.parse(text, fuzzy=True, dayfirst=dayfirst).date()
    except (ValueError, OverflowError):
        return None
