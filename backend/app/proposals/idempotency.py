"""Idempotency keys: the same email, action and payload always produce the same key."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.db.enums import ActionType

# LLM-written prose can differ between runs without changing what the action is.
_IGNORED_FIELDS = {ActionType.CREATE_REPLY_DRAFT: {"body"}}


def _normalize(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in value.items() if item not in (None, [], "")}
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    return value


def idempotency_key(gmail_message_id: str, action_type: ActionType, payload: dict[str, Any]) -> str:
    """sha256 over the message id, action type and normalized payload."""
    ignored = _IGNORED_FIELDS.get(action_type, set())
    kept = {key: value for key, value in payload.items() if key not in ignored}
    canonical = json.dumps(_normalize(kept), sort_keys=True, ensure_ascii=False, default=str)
    raw = "\x1f".join((gmail_message_id, action_type.value, canonical))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
