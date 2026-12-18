"""LLM wire format for classification and its conversion to the typed discriminated union.

The wire format is deliberately flat (a list of named fields) so the JSON schema
used for structured output stays simple; strict typing happens in
`app.schemas.extraction` when the wire output is converted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, TypeAdapter

from app.db.enums import Category
from app.parsing.values import parse_decimal
from app.schemas.extraction import FIELD_KINDS, LIST_FIELDS, ClassificationResult, FieldKind

SUMMARY_MAX_CHARS = 200


class LLMField(BaseModel):
    """One extracted field as returned by the model."""

    name: str
    value: str | None = None
    items: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)


class LLMClassificationOutput(BaseModel):
    """Exactly what the classification prompt asks the model to return."""

    category: Category
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str
    injection_suspected: bool
    injection_reasons: list[str] = Field(default_factory=list)
    fields: list[LLMField] = Field(default_factory=list)


_NULLABLE_STRING = {"anyOf": [{"type": "string"}, {"type": "null"}]}

# JSON schema sent to the provider as the structured-output format.
WIRE_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": [c.value for c in Category]},
        "confidence": {"type": "number"},
        "summary": {"type": "string"},
        "injection_suspected": {"type": "boolean"},
        "injection_reasons": {"type": "array", "items": {"type": "string"}},
        "fields": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "value": _NULLABLE_STRING,
                    "items": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "number"},
                    "evidence": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name", "value", "items", "confidence", "evidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "category",
        "confidence",
        "summary",
        "injection_suspected",
        "injection_reasons",
        "fields",
    ],
    "additionalProperties": False,
}

_RESULT_ADAPTER: TypeAdapter[ClassificationResult] = TypeAdapter(ClassificationResult)


def _with_timezone(raw: str, tz: ZoneInfo) -> str:
    parsed = datetime.fromisoformat(raw.strip())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.isoformat()


def _coerce_value(kind: FieldKind, field: LLMField, tz: ZoneInfo) -> Any:
    if field.name in LIST_FIELDS:
        items = [item.strip() for item in field.items if item.strip()]
        if kind is FieldKind.DATETIME_LIST:
            items = [_with_timezone(item, tz) for item in items]
        return items or None
    value = (field.value or "").strip()
    if not value:
        return None
    if kind is FieldKind.AMOUNT:
        amount = parse_decimal(value)
        if amount is None:
            raise ValueError(f"field {field.name!r}: {value!r} is not a number")
        return amount
    if kind is FieldKind.INTEGER_DURATION:
        amount = parse_decimal(value)
        if amount is None:
            raise ValueError(f"field {field.name!r}: {value!r} is not a number of minutes")
        return int(amount)
    if kind in (FieldKind.CURRENCY, FieldKind.ENUM):
        return value.upper() if kind is FieldKind.CURRENCY else value.lower()
    return value


def to_classification(output: LLMClassificationOutput, default_tz: str) -> ClassificationResult:
    """Convert wire output into the typed, category-specific result.

    Unknown field names are ignored (they can never reach a payload). Raises
    `pydantic.ValidationError` or `ValueError` when a value has the wrong type,
    which triggers the single retry in `llm.classify`.
    """
    tz = ZoneInfo(default_tz)
    kinds = FIELD_KINDS[output.category]
    fields: dict[str, Any] = {}
    for field in output.fields:
        kind = kinds.get(field.name)
        if kind is None or field.name in fields:
            continue
        fields[field.name] = {
            "value": _coerce_value(kind, field, tz),
            "confidence": field.confidence,
            "evidence": [span for span in field.evidence if span.strip()],
        }
    payload = {
        "category": output.category,
        "confidence": output.confidence,
        "summary": output.summary.strip()[:SUMMARY_MAX_CHARS],
        "injection_suspected": output.injection_suspected,
        "injection_reasons": [r for r in output.injection_reasons if r.strip()][:10],
        "fields": fields,
    }
    return _RESULT_ADAPTER.validate_python(payload)
