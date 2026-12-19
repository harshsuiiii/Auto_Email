"""Convert a Gmail API message resource into a `RawEmail`."""

from __future__ import annotations

import base64
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from email.utils import getaddresses
from typing import Any

from app.parsing.attachments import is_pdf
from app.parsing.prepare import RawAttachment, RawEmail

_ADDRESS = re.compile(r"^[^\s@<>\",;:]+@[^\s@<>\",;:]+\.[^\s@<>\",;:]+$")
_CHARSET = re.compile(r"charset=\"?([\w.:-]+)", re.IGNORECASE)
_GMAIL_AUTHSERV = "mx.google.com"

type FetchAttachment = Callable[[str], bytes]


def parse_message(
    message: dict[str, Any], fetch_attachment: FetchAttachment, max_attachment_bytes: int
) -> RawEmail:
    """Parse headers, bodies and attachments. Only PDFs within the size limit are downloaded."""
    payload = message.get("payload", {})
    headers = [(h["name"].lower(), h["value"]) for h in payload.get("headers", [])]
    senders = getaddresses([value for name, value in headers if name == "from"])
    name, address = senders[0] if len(senders) == 1 else ("", "")
    address = address.strip().lower()
    if not _ADDRESS.match(address) or len(address) > 320:
        address = ""

    texts: dict[str, list[str]] = {"text/plain": [], "text/html": []}
    attachments: list[RawAttachment] = []
    for part in _leaves(payload):
        mime, filename = part.get("mimeType", ""), part.get("filename", "")
        if not filename and mime in texts:
            texts[mime].append(_decode(part, fetch_attachment))
        elif filename:
            attachments.append(_attachment(part, fetch_attachment, max_attachment_bytes))

    return RawEmail(
        gmail_message_id=str(message["id"]),
        thread_id=message.get("threadId"),
        rfc_message_id=(_first(headers, "message-id") or "").strip()[:998] or None,
        from_address=address,
        from_name=name or None,
        sender_verified=bool(address) and is_sender_verified(headers, address),
        to_addresses=tuple(
            addr for _, addr in getaddresses([v for n, v in headers if n in ("to", "cc")]) if addr
        ),
        subject=_first(headers, "subject") or "",
        received_at=datetime.fromtimestamp(int(message.get("internalDate", 0)) / 1000, UTC),
        body_text="\n".join(texts["text/plain"]),
        body_html="\n".join(texts["text/html"]),
        attachments=tuple(attachments),
    )


def is_sender_verified(headers: list[tuple[str, str]], address: str) -> bool:
    """True when Gmail itself reported a DMARC pass for the domain in `From`.

    Only the topmost Authentication-Results header counts: Gmail prepends its own,
    and anything below it may have been written by the sender.
    """
    result = _first(headers, "authentication-results")
    if not result:
        return False
    authserv, _, results = result.partition(";")
    if authserv.strip().lower() != _GMAIL_AUTHSERV:
        return False
    dmarc = next((r for r in results.split(";") if r.strip().lower().startswith("dmarc=")), "")
    match = re.search(r"header\.from=([\w.-]+)", dmarc, re.IGNORECASE)
    return (
        dmarc.strip().lower().startswith("dmarc=pass")
        and match is not None
        and match.group(1).lower() == address.rpartition("@")[2]
    )


def _first(headers: list[tuple[str, str]], name: str) -> str | None:
    return next((value for key, value in headers if key == name), None)


def _leaves(part: dict[str, Any]) -> Iterator[dict[str, Any]]:
    if part.get("parts"):
        for child in part["parts"]:
            yield from _leaves(child)
    else:
        yield part


def _body_bytes(part: dict[str, Any], fetch: FetchAttachment) -> bytes:
    body = part.get("body", {})
    if body.get("data"):
        data: str = body["data"]
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    return fetch(body["attachmentId"]) if body.get("attachmentId") else b""


def _decode(part: dict[str, Any], fetch: FetchAttachment) -> str:
    raw = _body_bytes(part, fetch)
    content_type = next(
        (h["value"] for h in part.get("headers", []) if h["name"].lower() == "content-type"), ""
    )
    match = _CHARSET.search(content_type)
    for encoding in ("utf-8", match.group(1) if match else "latin-1"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _attachment(part: dict[str, Any], fetch: FetchAttachment, max_bytes: int) -> RawAttachment:
    mime, filename = part.get("mimeType", ""), part["filename"]
    size = int(part.get("body", {}).get("size", 0))
    wanted = is_pdf(filename, mime) and size <= max_bytes
    return RawAttachment(filename, mime, size, _body_bytes(part, fetch) if wanted else None)
