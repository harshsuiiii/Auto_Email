"""The only module that talks to the Gmail API.

It can read messages, apply labels it owns, and save or remove its own drafts.
There is deliberately no method that sends, forwards, trashes or deletes a message.
"""

from __future__ import annotations

import base64
from email.message import EmailMessage
from typing import Any

from googleapiclient.errors import HttpError


class HistoryExpiredError(Exception):
    """The stored historyId is too old; a fresh listing is needed."""


class GmailClient:
    """Narrow wrapper around a Gmail v1 service object."""

    def __init__(self, service: Any) -> None:
        self._users = service.users()

    # -- reading -----------------------------------------------------------------------------

    def current_history_id(self) -> str:
        """The mailbox's latest historyId."""
        return str(self._users.getProfile(userId="me").execute()["historyId"])

    def resolve_label_id(self, name: str) -> str | None:
        """Label id for a system id (INBOX) or a label name; None if it does not exist."""
        for label in self._users.labels().list(userId="me").execute().get("labels", []):
            if label["id"] == name or label["name"].casefold() == name.casefold():
                return str(label["id"])
        return None

    def list_recent_unread(self, label_id: str, limit: int) -> list[str]:
        """Ids of the newest unread messages carrying `label_id`."""
        response = (
            self._users.messages()
            .list(userId="me", labelIds=[label_id, "UNREAD"], maxResults=limit)
            .execute()
        )
        return [str(item["id"]) for item in response.get("messages", [])]

    def list_added_since(self, history_id: str, label_id: str) -> tuple[list[str], str]:
        """Ids of messages that entered `label_id` since `history_id`, plus the new cursor."""
        ids: dict[str, None] = {}
        cursor, page_token = history_id, None
        while True:
            try:
                response = (
                    self._users.history()
                    .list(
                        userId="me",
                        startHistoryId=history_id,
                        labelId=label_id,
                        historyTypes=["messageAdded", "labelAdded"],
                        pageToken=page_token,
                    )
                    .execute()
                )
            except HttpError as exc:
                if exc.resp.status == 404:
                    raise HistoryExpiredError(history_id) from exc
                raise
            for record in response.get("history", []):
                for added in record.get("messagesAdded", []):
                    if label_id in added["message"].get("labelIds", []):
                        ids[str(added["message"]["id"])] = None
                for labeled in record.get("labelsAdded", []):
                    if label_id in labeled.get("labelIds", []):
                        ids[str(labeled["message"]["id"])] = None
            cursor = str(response.get("historyId", cursor))
            page_token = response.get("nextPageToken")
            if not page_token:
                return list(ids), cursor

    def get_message(self, message_id: str) -> dict[str, Any]:
        """Full message resource."""
        message: dict[str, Any] = (
            self._users.messages().get(userId="me", id=message_id, format="full").execute()
        )
        return message

    def get_attachment(self, message_id: str, attachment_id: str) -> bytes:
        """Decoded attachment body."""
        response = (
            self._users.messages()
            .attachments()
            .get(userId="me", messageId=message_id, id=attachment_id)
            .execute()
        )
        return base64.urlsafe_b64decode(response["data"])

    # -- labels ------------------------------------------------------------------------------

    def ensure_label(self, name: str) -> str:
        """Return the label's id, creating the label if needed."""
        existing = self.resolve_label_id(name)
        if existing:
            return existing
        body = {"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"}
        return str(self._users.labels().create(userId="me", body=body).execute()["id"])

    def add_label(self, message_id: str, label_id: str) -> None:
        """Apply one label to a message."""
        self._modify(message_id, {"addLabelIds": [label_id]})

    def remove_label(self, message_id: str, label_id: str) -> None:
        """Remove one label from a message."""
        self._modify(message_id, {"removeLabelIds": [label_id]})

    def _modify(self, message_id: str, body: dict[str, list[str]]) -> None:
        self._users.messages().modify(userId="me", id=message_id, body=body).execute()

    # -- drafts ------------------------------------------------------------------------------

    def find_draft(self, rfc_message_id: str) -> str | None:
        """Id of the draft with this Message-ID header, if one exists."""
        query = f"rfc822msgid:{rfc_message_id.strip('<>')}"
        drafts = self._users.drafts().list(userId="me", q=query).execute().get("drafts", [])
        return str(drafts[0]["id"]) if drafts else None

    def create_draft(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        message_id: str,
        thread_id: str | None,
        in_reply_to: str | None,
    ) -> str:
        """Save a plain-text draft (never sent) and return its id."""
        mime = EmailMessage()
        mime["To"] = to
        mime["Subject"] = " ".join(subject.split())
        mime["Message-ID"] = message_id
        if in_reply_to:
            mime["In-Reply-To"] = in_reply_to
            mime["References"] = in_reply_to
        mime.set_content(body)
        message: dict[str, Any] = {"raw": base64.urlsafe_b64encode(mime.as_bytes()).decode()}
        if thread_id:
            message["threadId"] = thread_id
        created = self._users.drafts().create(userId="me", body={"message": message}).execute()
        return str(created["id"])

    def discard_draft(self, draft_id: str) -> None:
        """Remove a draft MailPilot created (undo)."""
        self._users.drafts().delete(userId="me", id=draft_id).execute()
