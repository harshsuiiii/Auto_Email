"""Turn your own emails, or Enron samples, into dataset rows that only need labels.

Accepts .eml files, .mbox files (for example from Google Takeout) and folders of plain
message files such as the Enron maildir. Addresses, phone numbers, long numbers, links and
participants' names are replaced before anything is written.

Usage, from backend/:
    uv run python ../eval/import_emails.py ~/mail-export --limit 20

The rows go to eval/dataset/private/to_label.jsonl, which is git-ignored. Read every row,
remove what the automatic clean-up missed, fill in the expected_* keys, then run:
    uv run python ../eval/runner.py --emails ../eval/dataset/private/to_label.jsonl
"""

from __future__ import annotations

import argparse
import json
import mailbox
import re
from collections.abc import Iterator
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from pathlib import Path
from typing import Any

from app.parsing.html_strip import html_to_text

OUTPUT = Path(__file__).resolve().parent / "dataset" / "private" / "to_label.jsonl"
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_PHONE = re.compile(r"(?<![\w/-])\+?\(?\d[\d() -]{8,}\d(?![\w/-])")
_LONG_NUMBER = re.compile(r"\b\d{9,}\b")


class Anonymizer:
    """Replaces personal data, giving the same person the same stand-in within one email."""

    def __init__(self) -> None:
        self._people: dict[str, str] = {}
        self._names: dict[str, str] = {}

    def person(self, name: str, address: str) -> str:
        """Register a participant and return the replacement `Name <address>`."""
        alias = self._address(address)
        number = alias.split("@")[0].removeprefix("person")
        replacement = f"Person {number}"
        for part in re.findall(r"[^\W\d_]{3,}", name):
            self._names.setdefault(part, replacement)
        return f"{replacement} <{alias}>" if name else alias

    def _address(self, address: str) -> str:
        key = address.lower()
        return self._people.setdefault(key, f"person{len(self._people) + 1}@example.test")

    def clean(self, text: str) -> str:
        """Replace links, addresses, phone numbers, long numbers and known names."""
        text = _URL.sub("https://example.test", text)
        text = _ADDRESS.sub(lambda match: self._address(match.group()), text)
        text = _PHONE.sub("+00 00000 00000", text)
        text = _LONG_NUMBER.sub(lambda match: "0" * len(match.group()), text)
        for name, replacement in self._names.items():
            text = re.sub(rf"\b{re.escape(name)}\b", replacement, text, flags=re.IGNORECASE)
        return re.sub(r"\b(Person \d+)(?: \1\b)+", r"\1", text)


def messages(path: Path) -> Iterator[EmailMessage]:
    """Every message in a file or, recursively, in a folder."""
    parser = BytesParser(policy=policy.default)
    files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
    for file in files:
        if file.suffix.lower() == ".mbox":
            for item in mailbox.mbox(file, create=False):
                yield parser.parsebytes(item.as_bytes())  # type: ignore[misc]
        else:
            yield parser.parsebytes(file.read_bytes())  # type: ignore[misc]


def to_row(message: EmailMessage, number: int) -> dict[str, Any] | None:
    """An anonymized, unlabelled dataset row, or None for a message without text."""
    part = message.get_body(("plain", "html"))
    if part is None:
        return None
    body = part.get_content()
    if part.get_content_subtype() == "html":
        body = html_to_text(body).text
    if not body.strip():
        return None
    anonymizer = Anonymizer()
    senders = getaddresses([str(message.get("From", ""))])
    recipients = getaddresses([str(message.get(name, "")) for name in ("To", "Cc")])
    people = [anonymizer.person(*pair) for pair in [*senders, *recipients] if pair[1]]
    row: dict[str, Any] = {
        "id": f"own-{number:03}",
        "from": people[0] if people else "unknown@example.test",
        "subject": anonymizer.clean(str(message.get("Subject", ""))),
        "body": anonymizer.clean(body).strip(),
    }
    try:
        received = parsedate_to_datetime(str(message.get("Date", "")))
        row["received_at"] = received.astimezone().isoformat()
    except ValueError:
        pass  # the runner uses its default date
    row |= {"expected_category": "", "expected_fields": {}, "expected_actions": {}, "notes": ""}
    return row


def main(argv: list[str] | None = None) -> None:
    """Convert messages and write them for labelling."""
    parser = argparse.ArgumentParser(description="Import your own emails for evaluation.")
    parser.add_argument("path", type=Path, help=".eml or .mbox file, or a folder")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args(argv)
    if args.output.exists():
        raise SystemExit(f"{args.output} already exists. Rename it to keep your labels.")
    rows: list[dict[str, Any]] = []
    for message in messages(args.path.expanduser()):
        if len(rows) >= args.limit:
            break
        row = to_row(message, len(rows) + 1)
        if row:
            rows.append(row)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    args.output.write_text(lines, encoding="utf-8", newline="\n")
    print(f"Wrote {len(rows)} rows to {args.output}")
    print("Automatic clean-up is not perfect: read every row before you use or share it.")


if __name__ == "__main__":
    main()
