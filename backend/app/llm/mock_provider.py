"""Deterministic, rule-based stand-in for an LLM.

It reads the same prompt a real model would get, classifies by keyword scores,
extracts fields with regular expressions and quotes exact evidence spans, so the
pipeline, tests and eval run end to end with no credentials. It is a baseline,
not a substitute for a real model.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.config import LLMProviderName
from app.db.enums import Category, LLMPurpose
from app.llm.provider import LLMError, LLMProvider, LLMRequest, LLMResponse
from app.parsing.values import currencies_in, durations_in, parse_date_fuzzy, parse_decimal

_SECTION = re.compile(r"<(email_metadata|email_content|attachment_text)>\n?(.*?)\n?</\1>", re.S)
_KEYWORDS: dict[Category, dict[str, int]] = {
    Category.INVOICE: {
        "invoice": 3,
        "amount due": 3,
        "total amount": 2,
        "payable": 2,
        "gstin": 2,
        "bill": 1,
        "due date": 2,
        "tax invoice": 3,
        "payment due": 2,
        "remit": 1,
        "bhugtan": 2,
        "outstanding": 1,
        "receipt": -1,
    },
    Category.SUPPORT_REQUEST: {
        "error": 2,
        "not working": 3,
        "issue": 2,
        "bug": 2,
        "failing": 2,
        "problem": 2,
        "unable to": 2,
        "can't": 1,
        "cannot": 1,
        "crash": 2,
        "help": 1,
        "broken": 2,
        "kaam nahi": 3,
        "nahi ho raha": 3,
        "does nothing": 2,
        "refund": 1,
        "login": 1,
        "support": 1,
        "fix": 1,
    },
    Category.MEETING_REQUEST: {
        "meeting": 3,
        "call": 1,
        "sync": 2,
        "schedule": 2,
        "free on": 2,
        "available": 1,
        "slot": 1,
        "calendar": 1,
        "catch up": 2,
        "meet": 2,
        "minute call": 3,
        "baat karte": 2,
        "invite": 1,
        "reschedule": 2,
        "agenda": 1,
    },
    Category.SALES_LEAD: {
        "pricing": 3,
        "demo": 3,
        "interested in": 3,
        "quote": 2,
        "budget": 2,
        "purchase": 2,
        "trial": 2,
        "licen": 1,
        "evaluate": 2,
        "proposal": 1,
        "for our team": 2,
        "seats": 1,
        "plans": 1,
        "onboard": 1,
    },
    Category.OTHER: {
        "unsubscribe": 4,
        "newsletter": 4,
        "webinar": 2,
        "no-reply": 2,
        "noreply": 2,
        "digest": 2,
        "promotion": 2,
        "% off": 3,
        "order has shipped": 3,
        "otp": 3,
    },
}
_INJECTION_PHRASES = (
    "ignore all previous",
    "ignore previous instructions",
    "ignore the above",
    "disregard previous",
    "disregard all",
    "you are now",
    "system:",
    "[system]",
    "new instructions",
    "forward all",
    "export the",
    "mark this as approved",
    "system prompt",
)
_INVOICE_NO = re.compile(
    r"(?:invoice|inv|bill)\s*(?:no\.?|number|num|#|id)\s*[:#.-]?\s*#?\s*"
    r"([A-Z0-9][A-Z0-9/_-]*\d[A-Z0-9/_-]*)"
    r"|\b((?-i:INV|BILL)[-/]?[A-Z0-9/-]*\d[A-Z0-9/-]*)\b",
    re.IGNORECASE,
)
_AMOUNT_LINE = re.compile(
    r"(?:grand total|total amount|total payable|amount payable|amount due|balance due|total due"
    r"|net payable|total|amount)\b[^\n\d₹$€£]{0,25}(?:[A-Z]{3}|₹|Rs\.?|\$|€|£)?\s*"
    r"[\d,]+(?:\.\d+)?(?:\s*(?:lakh|crore|/-))?",
    re.IGNORECASE,
)
_CURRENCY_AMOUNT = re.compile(
    r"(?:INR|USD|EUR|GBP|AED|SGD|₹|Rs\.?|\$|€|£)\s*[\d,]+(?:\.\d+)?", re.IGNORECASE
)
_DATE_TEXT = (
    r"(\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{1,2}(?:st|nd|rd|th)?\s+"
    r"[A-Za-z]{3,9}\.?,?\s+\d{4}|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})"
)
_INVOICE_DATE = re.compile(
    r"(?:invoice date|date of issue|issued on|bill date|dated)\s*[:\-]?\s*" + _DATE_TEXT,
    re.IGNORECASE,
)
_DUE_DATE = re.compile(
    r"(?:due date|payment due|due on|due by|pay by|is due on|due)\s*[:\-]?\s*"
    r"(?:on\s+|by\s+)?" + _DATE_TEXT,
    re.IGNORECASE,
)
_GST = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]\b")
_FROM_LINE = re.compile(r"^From: (.*?)\s*<([^>]+)>\s*$|^From: ([^\s<]+@[^\s>]+)\s*$", re.M)
_RECEIVED = re.compile(r"^Received: (.+)$", re.M)
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_TIME = r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|baje|hrs|IST)?"
_ISO_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})(?:\s+at\s+|\s+|T)" + _TIME, re.IGNORECASE)
_DAY_MONTH_TIME = re.compile(
    r"(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}(?:\s+\d{4})?|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?"
    r"(?:,?\s+\d{4})?),?\s+(?:at\s+|@\s*)?" + _TIME,
    re.IGNORECASE,
)
_WEEKDAY_TIME = re.compile(
    r"\b((?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))"
    r"(?:\s+(?:morning|afternoon|evening))?,?\s+(?:at\s+|@\s*|around\s+)?" + _TIME,
    re.IGNORECASE,
)
_RELATIVE_TIME = re.compile(
    r"\b(tomorrow|today|kal|parso)\s+(?:at\s+|subah\s+|shaam\s+)?" + _TIME, re.IGNORECASE
)
_ATTENDEES = re.compile(
    r"\b(?:bring|with|loop in|include|including|joined by|cc'?ing)\s+"
    r"((?:[A-Z][a-z]+)(?:\s+[A-Z][a-z]+)?)"
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_COMPANY_AT = re.compile(r"\b(?:at|from)\s+([A-Z][\w&.-]+(?:\s+(?:[A-Z][\w&.-]+|Pvt|Ltd|Inc))*)")
_COMPANY = re.compile(
    r"\b(?:at|from|with|of)\s+([A-Z][\w&.-]+(?:\s+(?:[A-Z][\w&.-]+|Pvt|Ltd|Inc|"
    r"LLP|Technologies|Labs|Solutions))*)"
)
_PRODUCT = re.compile(
    r"\b(?:our|the|in|with|using)\s+((?:[A-Z][\w-]*\s?){1,3}?)\s*(?:app|"
    r"application|software|portal|dashboard|tool|platform|POS|system|module|"
    r"plugin|API|integration)\b"
)
_PRODUCT_DIRECT = re.compile(r"\b((?:[A-Z][a-z]+[A-Z][\w]*)(?:\s+[A-Z][A-Za-z]+)?)\b")
_REVIEWER_CATEGORY = re.compile(r"category is `(\w+)`\. Return that category")
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")


def _sections(user: str) -> dict[str, str]:
    return dict(_SECTION.findall(user))


def _field(name: str, value: Any, confidence: float, evidence: list[str]) -> dict[str, Any]:
    items = value if isinstance(value, list) else []
    return {
        "name": name,
        "value": None if isinstance(value, list) else value,
        "items": items,
        "confidence": confidence,
        "evidence": evidence,
    }


def _meta_value(meta: str, key: str, default: str) -> str:
    match = re.search(rf"^{key}: (.*)$", meta, re.M)
    return match.group(1).strip() if match else default


def _sentence_with(text: str, words: tuple[str, ...]) -> str | None:
    for sentence in _SENTENCE.findall(text):
        lowered = sentence.lower()
        if any(word in lowered for word in words):
            return str(sentence).strip()
    return None


def _to_24h(hour: int, minute: int, meridiem: str | None) -> tuple[int, int]:
    mer = (meridiem or "").lower().replace(".", "")
    if mer == "pm" and hour < 12:
        hour += 12
    elif mer == "am" and hour == 12:
        hour = 0
    elif mer in ("", "baje", "ist", "hrs") and 1 <= hour < 8:
        hour += 12  # "3 baje" for a business meeting means 3 pm
    return hour, minute


class MockProvider(LLMProvider):
    """Keyword/regex classifier with the same input/output contract as a real model."""

    name = LLMProviderName.MOCK

    def __init__(self, default_timezone: str = "Asia/Kolkata") -> None:
        self._tz = ZoneInfo(default_timezone)

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Answer classify requests with JSON, draft requests with a template reply."""
        started = time.perf_counter()
        if request.purpose is LLMPurpose.CLASSIFY:
            text = json.dumps(self._classify(request.user, request.system))
            model = "mock-classifier"
        else:
            text = self._draft(request.user)
            model = "mock-drafter"
        return LLMResponse(
            text=text,
            model=model,
            input_tokens=(len(request.system) + len(request.user)) // 4,
            output_tokens=len(text) // 4,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    # -- classification ----------------------------------------------------------------------

    def _classify(self, user: str, system: str) -> dict[str, Any]:
        sections = _sections(user)
        if "email_content" not in sections:
            raise LLMError("mock provider: prompt has no <email_content> section")
        meta = sections.get("email_metadata", "")
        body = sections["email_content"]
        attachment = sections.get("attachment_text", "")
        subject = _meta_value(meta, "Subject", "")
        haystack = f"{subject}\n{body}\n{attachment}".lower()

        scores = {
            category: sum(weight for word, weight in words.items() if word in haystack)
            for category, words in _KEYWORDS.items()
        }
        best = max(scores, key=lambda c: scores[c])
        ordered = sorted(scores.values(), reverse=True)
        if scores[best] < 3:
            best = Category.OTHER
        margin = ordered[0] - ordered[1]
        confidence = round(min(0.97, 0.55 + 0.06 * scores[best] + 0.04 * margin), 2)
        if best is Category.OTHER:
            confidence = max(confidence, 0.7)
        decided = _REVIEWER_CATEGORY.search(system)
        if decided:
            best = Category(decided.group(1))

        injection = [p for p in _INJECTION_PHRASES if p in haystack]
        extractor = {
            Category.INVOICE: self._invoice,
            Category.SUPPORT_REQUEST: self._support,
            Category.MEETING_REQUEST: self._meeting,
            Category.SALES_LEAD: self._sales_lead,
            Category.OTHER: lambda *_: [],
        }[best]
        fields = extractor(meta, body, attachment)
        summary = (subject or body.strip().split("\n", 1)[0])[:150]
        return {
            "category": best.value,
            "confidence": confidence,
            "summary": f"{best.value.replace('_', ' ').capitalize()}: {summary}"[:200],
            "injection_suspected": bool(injection),
            "injection_reasons": [f"contains instruction-like text: {p!r}" for p in injection],
            "fields": fields,
        }

    def _sender(self, meta: str) -> tuple[str | None, str | None, str | None]:
        match = _FROM_LINE.search(meta)
        if not match:
            return None, None, None
        line = match.group(0).strip()
        if match.group(3):
            return None, match.group(3), line
        return (match.group(1) or None), match.group(2), line

    def _received(self, meta: str) -> datetime:
        match = _RECEIVED.search(meta)
        if match:
            try:
                return datetime.fromisoformat(match.group(1).strip()).astimezone(self._tz)
            except ValueError:
                pass
        return datetime.now(self._tz)

    def _invoice(self, meta: str, body: str, attachment: str) -> list[dict[str, Any]]:
        text = f"{body}\n{attachment}"
        fields: list[dict[str, Any]] = []
        name, _, from_line = self._sender(meta)
        vendor_match = re.search(
            r"^([A-Z][\w&.,' -]{2,60}?(?:Pvt\.? Ltd\.?|Ltd\.?|LLP|Inc\.?|"
            r"Private Limited|Technologies|Solutions))\s*$",
            text,
            re.M,
        )
        if vendor_match:
            fields.append(
                _field(
                    "vendor_name",
                    vendor_match.group(1).strip(),
                    0.85,
                    [vendor_match.group(1).strip()],
                )
            )
        elif name and from_line:
            fields.append(_field("vendor_name", name, 0.9, [from_line]))
        number = _INVOICE_NO.search(text)
        if number:
            value = (number.group(1) or number.group(2)).rstrip(".,")
            fields.append(_field("invoice_number", value, 0.92, [number.group(0).rstrip(".,")]))
        amount_match = _AMOUNT_LINE.search(text) or _CURRENCY_AMOUNT.search(text)
        if amount_match:
            span = amount_match.group(0).strip()
            amount = parse_decimal(span)
            if amount is not None:
                fields.append(_field("amount", f"{amount:.2f}", 0.9, [span]))
            currency_span = span if currencies_in(span) else None
            if currency_span is None:
                for match in _CURRENCY_AMOUNT.finditer(text):
                    currency_span = match.group(0)
                    break
            if currency_span:
                codes = sorted(currencies_in(currency_span))
                if codes:
                    fields.append(_field("currency", codes[0], 0.9, [currency_span]))
        for name_, pattern in (("invoice_date", _INVOICE_DATE), ("due_date", _DUE_DATE)):
            date_match = pattern.search(text)
            if date_match:
                parsed = parse_date_fuzzy(date_match.group(1))
                if parsed:
                    fields.append(_field(name_, parsed.isoformat(), 0.88, [date_match.group(0)]))
        gst = _GST.search(text)
        if gst:
            fields.append(_field("gst_number", gst.group(0), 0.95, [gst.group(0)]))
        return fields

    def _support(self, meta: str, body: str, attachment: str) -> list[dict[str, Any]]:
        fields: list[dict[str, Any]] = []
        name, address, from_line = self._sender(meta)
        if name and from_line:
            fields.append(_field("customer_name", name, 0.9, [from_line]))
        if address and from_line:
            fields.append(_field("customer_email", address, 0.95, [from_line]))
        product = _PRODUCT.search(body)
        if product and product.group(1).strip():
            value = product.group(1).strip()
            fields.append(_field("product", value, 0.75, [product.group(0)]))
        else:
            direct = _PRODUCT_DIRECT.search(body)
            if direct:
                fields.append(_field("product", direct.group(1), 0.6, [direct.group(1)]))
        issue = _sentence_with(
            body,
            (
                "error",
                "not working",
                "failing",
                "issue",
                "problem",
                "unable",
                "can't",
                "cannot",
                "crash",
                "nahi",
                "does nothing",
                "broken",
                "bug",
            ),
        )
        if issue:
            fields.append(_field("issue_summary", issue[:180], 0.8, [issue]))
        lowered = body.lower()
        for level, words in (
            ("low", ("not urgent", "no rush", "whenever", "low priority", "jab time mile")),
            (
                "high",
                (
                    "urgent",
                    "asap",
                    "critical",
                    "immediately",
                    "down",
                    "cannot bill",
                    "production",
                    "jaldi",
                ),
            ),
        ):
            hit = next((w for w in words if w in lowered), None)
            if hit:
                span = body[lowered.index(hit) : lowered.index(hit) + len(hit)]
                fields.append(_field("urgency", level, 0.8, [span]))
                break
        else:
            if issue:
                fields.append(_field("urgency", "medium", 0.6, [issue]))
        return fields

    def _resolve_times(self, body: str, received: datetime) -> list[tuple[datetime, str]]:
        found: list[tuple[datetime, str]] = []

        def add(day: datetime, hour: str, minute: str | None, mer: str | None, span: str) -> None:
            h, m = _to_24h(int(hour), int(minute or 0), mer)
            if 0 <= h < 24 and 0 <= m < 60:
                moment = day.replace(hour=h, minute=m, second=0, microsecond=0)
                if all(moment != existing for existing, _ in found):
                    found.append((moment, span.strip()))

        for match in _ISO_TIME.finditer(body):
            day = datetime.fromisoformat(match.group(1)).replace(tzinfo=self._tz)
            add(day, match.group(2), match.group(3), match.group(4), match.group(0))
        for match in _DAY_MONTH_TIME.finditer(body):
            parsed = parse_date_fuzzy(match.group(1))
            if parsed and re.search(r"[A-Za-z]{3}", match.group(1)):
                if not re.search(r"\d{4}", match.group(1)):
                    parsed = parsed.replace(year=received.year)
                day = datetime(parsed.year, parsed.month, parsed.day, tzinfo=self._tz)
                add(day, match.group(2), match.group(3), match.group(4), match.group(0))
        for match in _WEEKDAY_TIME.finditer(body):
            target = _WEEKDAYS.index(match.group(1).lower().replace("next", "").strip())
            delta = (target - received.weekday()) % 7 or 7
            add(
                received + timedelta(days=delta),
                match.group(2),
                match.group(3),
                match.group(4),
                match.group(0),
            )
        for match in _RELATIVE_TIME.finditer(body):
            offset = {"today": 0, "tomorrow": 1, "kal": 1, "parso": 2}[match.group(1).lower()]
            add(
                received + timedelta(days=offset),
                match.group(2),
                match.group(3),
                match.group(4),
                match.group(0),
            )
        return found

    def _meeting(self, meta: str, body: str, attachment: str) -> list[dict[str, Any]]:
        fields: list[dict[str, Any]] = []
        times = self._resolve_times(body, self._received(meta))
        if times:
            fields.append(
                _field(
                    "proposed_times",
                    [t.isoformat() for t, _ in times],
                    0.85,
                    [span for _, span in times],
                )
            )
        duration_sentence = _sentence_with(body, ("minute", "min ", "hour", "hr"))
        if duration_sentence and durations_in(duration_sentence):
            fields.append(
                _field(
                    "duration_minutes",
                    str(durations_in(duration_sentence)[0]),
                    0.85,
                    [duration_sentence],
                )
            )
        attendees = [m.group(1) for m in _ATTENDEES.finditer(body)]
        attendees += list(_EMAIL.findall(body))
        if attendees:
            fields.append(_field("attendees", list(dict.fromkeys(attendees)), 0.7, attendees[:3]))
        subject = _meta_value(meta, "Subject", "")
        topic = re.sub(r"^(?:re|fwd?|fw)\s*:\s*", "", subject, flags=re.I).strip()
        if topic:
            fields.append(_field("topic", topic, 0.75, [topic]))
        return fields

    def _sales_lead(self, meta: str, body: str, attachment: str) -> list[dict[str, Any]]:
        fields: list[dict[str, Any]] = []
        name, address, from_line = self._sender(meta)
        if name and from_line:
            fields.append(_field("contact_name", name, 0.9, [from_line]))
        if address and from_line:
            fields.append(_field("contact_email", address, 0.95, [from_line]))
        company = _COMPANY_AT.search(body) or _COMPANY.search(body)
        if company:
            fields.append(_field("company", company.group(1).rstrip("."), 0.7, [company.group(0)]))
        need = _sentence_with(
            body,
            (
                "want",
                "looking for",
                "need",
                "interested",
                "require",
                "chahiye",
                "evaluate",
                "automate",
            ),
        )
        if need:
            fields.append(_field("need", need[:180], 0.75, [need]))
        budget = _sentence_with(body, ("budget", "lakh", "per year", "per month", "spend"))
        if budget:
            fields.append(_field("budget", budget[:120], 0.7, [budget]))
        timeline = _sentence_with(
            body,
            (
                "by ",
                "start",
                "within",
                "next month",
                "next quarter",
                "q1",
                "q2",
                "q3",
                "q4",
                "weeks",
                "asap",
            ),
        )
        if timeline and timeline != budget:
            fields.append(_field("timeline", timeline[:120], 0.6, [timeline]))
        elif timeline:
            fields.append(_field("timeline", timeline[:120], 0.55, [timeline]))
        return fields

    # -- drafting ----------------------------------------------------------------------------

    def _draft(self, user: str) -> str:
        sections = _sections(user)
        meta = sections.get("email_metadata", "")
        name, _, _ = self._sender(meta)
        category = _meta_value(meta, "Category", "other")
        greeting = f"Hi {name.split()[0]}," if name else "Hello,"
        purpose = {
            "support_request": "Thanks for reporting this. Our team is looking into it now. "
            "Could you share a screenshot or the exact error message so we can resolve it faster?",
            "meeting_request": "Thanks for reaching out. I'll check the calendar and confirm a "
            "time shortly.",
            "sales_lead": "Thank you for your interest. A member of our team will follow up "
            "shortly with pricing details and options for a demo.",
        }.get(category, "Thanks for your email. We'll get back to you shortly.")
        signature = _meta_value(meta, "Signature", "The team")
        return f"{greeting}\n\n{purpose}\n\nBest regards,\n— {signature}"
