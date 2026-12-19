"""Guarantees from the security model, checked against the source code itself."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.config import BACKEND_DIR
from app.db.enums import ActionType
from app.ingestion.gmail_client import GmailClient

SOURCES = sorted((BACKEND_DIR / "app").rglob("*.py")) + sorted(
    (BACKEND_DIR / "scripts").glob("*.py")
)
# Gmail and SMTP verbs that would send, forward, or destroy mail.
FORBIDDEN_CALLS = {
    "send",
    "sendmail",
    "send_message",
    "trash",
    "batchDelete",
    "insert_message",
    "forwardingAddresses",
    "updateAutoForwarding",
}
FORBIDDEN_IMPORTS = {"smtplib", "aiosmtplib", "sendgrid", "mailgun", "stripe", "razorpay"}
# The only modules that may call something named "delete", and what they delete.
DELETE_ALLOWED = {
    "gmail_client.py",  # drafts MailPilot created
    "calendar.py",  # holds MailPilot created
    "crm_local.py",  # leads MailPilot created
}


def calls(path: Path) -> list[tuple[str, int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        (node.func.attr, node.lineno)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    ]


def test_sources_were_found() -> None:
    assert len(SOURCES) > 60


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_no_code_sends_forwards_or_deletes_mail(path: Path) -> None:
    found = calls(path)
    assert [c for c in found if c[0] in FORBIDDEN_CALLS] == []
    if path.name not in DELETE_ALLOWED:
        assert [c for c in found if c[0] == "delete"] == []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = {
        name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module or ""]
        )
    }
    assert imported & FORBIDDEN_IMPORTS == set()


def test_gmail_delete_is_only_for_drafts() -> None:
    source = (BACKEND_DIR / "app/ingestion/gmail_client.py").read_text(encoding="utf-8")
    assert re.findall(r"(\w+)\(\)\.delete\(", source) == ["drafts"]


def test_gmail_client_surface_is_fixed() -> None:
    """A new Gmail capability has to be added here on purpose."""
    assert {name for name in vars(GmailClient) if not name.startswith("_")} == {
        "current_history_id",
        "resolve_label_id",
        "list_recent_unread",
        "list_added_since",
        "get_message",
        "get_attachment",
        "ensure_label",
        "add_label",
        "remove_label",
        "find_draft",
        "create_draft",
        "discard_draft",
    }


def test_only_gmail_client_uses_the_gmail_service() -> None:
    users = [p.name for p in SOURCES if any(name == "users" for name, _ in calls(p))]
    assert users == ["gmail_client.py"]


def test_action_allowlist_is_fixed() -> None:
    assert {action.value for action in ActionType} == {
        "label_email",
        "log_invoice_to_sheet",
        "create_ticket",
        "add_lead_to_crm",
        "create_calendar_hold",
        "create_reply_draft",
        "no_action",
    }


def test_no_hardcoded_secrets() -> None:
    pattern = re.compile(r"gsk_\w{20,}|sk-ant-\w{10,}|pat-na\d-\w+|AIza[\w-]{30,}|ya29\.[\w-]+")
    assert [p.name for p in SOURCES if pattern.search(p.read_text(encoding="utf-8"))] == []
