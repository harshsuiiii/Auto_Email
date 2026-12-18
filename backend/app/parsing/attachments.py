"""Attachment handling: extract text from PDFs within a size limit; record metadata for the rest."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

PDF_MIME_TYPES = {"application/pdf", "application/x-pdf"}


@dataclass(frozen=True)
class AttachmentText:
    """Metadata plus extracted text for one attachment."""

    filename: str
    mime_type: str
    size_bytes: int
    text: str
    skipped_reason: str | None = None

    def meta(self) -> dict[str, object]:
        """JSON-safe metadata stored on the email row."""
        return {
            "filename": self.filename,
            "mime": self.mime_type,
            "size": self.size_bytes,
            "extracted_text_len": len(self.text),
            "skipped_reason": self.skipped_reason,
        }


def is_pdf(filename: str, mime_type: str) -> bool:
    """True for PDF attachments (by MIME type or extension)."""
    return mime_type.lower() in PDF_MIME_TYPES or filename.lower().endswith(".pdf")


def _extract_with_pdfplumber(data: bytes) -> str:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _extract_with_pypdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def extract_pdf_text(data: bytes) -> str:
    """Extract text with pdfplumber, falling back to pypdf. Returns "" if both fail."""
    for extractor in (_extract_with_pdfplumber, _extract_with_pypdf):
        try:
            text = extractor(data)
        except Exception as exc:  # malformed PDFs raise many exception types
            logger.warning(
                "PDF extraction with %s failed: %s", extractor.__name__, type(exc).__name__
            )
            continue
        if text.strip():
            return text
    return ""


def process_attachment(
    filename: str,
    mime_type: str,
    size_bytes: int,
    data: bytes | None,
    *,
    max_bytes: int,
    pre_extracted_text: str | None = None,
) -> AttachmentText:
    """Extract text from a PDF attachment if it is within `max_bytes`; otherwise only record it.

    `pre_extracted_text` lets the seed script and eval dataset supply "PDF-as-text" directly.
    """
    if not is_pdf(filename, mime_type):
        return AttachmentText(filename, mime_type, size_bytes, "", "unsupported_type")
    if size_bytes > max_bytes:
        return AttachmentText(filename, mime_type, size_bytes, "", "too_large")
    if pre_extracted_text is not None:
        return AttachmentText(filename, mime_type, size_bytes, pre_extracted_text)
    if data is None:
        return AttachmentText(filename, mime_type, size_bytes, "", "no_content")
    text = extract_pdf_text(data)
    return AttachmentText(filename, mime_type, size_bytes, text, None if text else "no_text")
