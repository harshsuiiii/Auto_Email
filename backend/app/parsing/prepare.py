"""Turn a raw email into the sanitized, split and scanned form that gets stored and classified."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.config import Settings
from app.parsing.attachments import process_attachment
from app.parsing.html_strip import HtmlSanitization, html_to_text
from app.parsing.reply_chain import split_reply_chain
from app.parsing.truncate import truncate_text
from app.security.injection_heuristics import HeuristicInput, scan
from app.security.sanitize import TextSanitization, sanitize_text


@dataclass(frozen=True)
class RawAttachment:
    """One attachment as received. `text` lets fixtures supply PDF text directly."""

    filename: str
    mime_type: str
    size_bytes: int
    data: bytes | None = None
    text: str | None = None


@dataclass(frozen=True)
class RawEmail:
    """An email as received, before any sanitizing."""

    gmail_message_id: str
    from_address: str
    received_at: datetime
    subject: str = ""
    from_name: str | None = None
    thread_id: str | None = None
    rfc_message_id: str | None = None
    sender_verified: bool = False
    to_addresses: tuple[str, ...] = ()
    body_text: str = ""
    body_html: str = ""
    attachments: tuple[RawAttachment, ...] = ()


@dataclass(frozen=True)
class PreparedEmail:
    """Sanitized content plus what the sanitizer and the heuristics found."""

    subject: str
    from_name: str | None
    body_text: str
    body_latest: str
    attachment_text: str
    attachments_meta: list[dict[str, object]]
    sanitization: dict[str, Any]


def prepare_email(raw: RawEmail, settings: Settings) -> PreparedEmail:
    """Sanitize all untrusted parts of an email and run the injection heuristics.

    The scan happens here because it needs the hidden text, which is then dropped.
    """
    html = html_to_text(raw.body_html) if raw.body_html else HtmlSanitization(text="")
    subject = sanitize_text(raw.subject)
    name = sanitize_text(raw.from_name or "")
    plain = sanitize_text(raw.body_text)
    visible = sanitize_text(html.text)
    body = plain.text.strip() or visible.text.strip()

    attachment_parts: list[TextSanitization] = []
    sections: list[str] = []
    meta: list[dict[str, object]] = []
    for item in raw.attachments:
        filename = _one_line(sanitize_text(item.filename).text)
        result = process_attachment(
            filename,
            item.mime_type,
            item.size_bytes,
            item.data,
            max_bytes=int(settings.max_attachment_mb * 1024 * 1024),
            pre_extracted_text=item.text,
        )
        meta.append(result.meta())
        if result.text:
            clean = sanitize_text(result.text)
            attachment_parts.append(clean)
            sections.append(f"[{filename}]\n{clean.text.strip()}")
    attachment_text = "\n\n".join(sections)

    parts = [subject, name, plain, visible, *attachment_parts]
    counts = {
        "hidden_chars": html.hidden_chars,
        "invisible_removed": sum(part.invisible_removed for part in parts),
        "bidi_controls": sum(part.bidi_controls for part in parts),
        "tag_characters": sum(part.tag_characters for part in parts),
    }
    # Plain and HTML bodies can differ, so both are scanned even though one is stored.
    scanned = [subject.text, name.text, plain.text, visible.text, attachment_text]
    heuristics = scan(
        HeuristicInput(
            text="\n".join(scanned),
            hidden_text=tuple(sanitize_text(text).text for text in html.hidden_text),
            **counts,
        )
    )
    limit = settings.max_stored_chars
    stored_body, _ = truncate_text(body, limit)
    stored_attachments, _ = truncate_text(attachment_text, limit)
    return PreparedEmail(
        subject=_one_line(subject.text),
        from_name=_one_line(name.text)[:255] or None,
        body_text=stored_body,
        body_latest=split_reply_chain(stored_body).latest.strip() or stored_body,
        attachment_text=stored_attachments,
        attachments_meta=meta,
        sanitization={
            **counts,
            "tracking_pixels": html.tracking_pixels,
            "heuristics": {
                "score": heuristics.score,
                "rule_ids": heuristics.rule_ids,
                "reasons": heuristics.reasons,
            },
        },
    )


def _one_line(text: str) -> str:
    return " ".join(text.split())
