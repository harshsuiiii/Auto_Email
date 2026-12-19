"""add_lead_to_crm with CRM_BACKEND=hubspot: a HubSpot contact."""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.executors.base import (
    ExecutionContext,
    ExecutionResult,
    Executor,
    ExecutorError,
    is_retryable_status,
)
from app.schemas.actions import LeadPayload

HUBSPOT_BASE_URL = "https://api.hubapi.com"
_CONTACTS = "/crm/v3/objects/contacts"
_EXISTING_ID = re.compile(r"Existing ID:\s*(\d+)")


def build_hubspot_client(token: str) -> httpx.Client:
    """HTTP client bound to the HubSpot API host."""
    return httpx.Client(
        base_url=HUBSPOT_BASE_URL, headers={"Authorization": f"Bearer {token}"}, timeout=20
    )


class HubSpotExecutor(Executor[LeadPayload]):
    """HubSpot rejects a duplicate email with 409, which makes creation idempotent."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise ExecutorError("could not reach HubSpot") from exc

    def execute(self, ctx: ExecutionContext, payload: LeadPayload) -> ExecutionResult:
        """Create the contact. An existing contact is linked, never overwritten."""
        if not payload.email:
            # Without an email HubSpot cannot spot duplicates, so a retry could create two.
            raise ExecutorError("a HubSpot contact needs an email address", retryable=False)
        first, _, last = (payload.name or "").partition(" ")
        extras = [("Need", payload.need), ("Budget", payload.budget), ("When", payload.timeline)]
        properties = {
            "email": payload.email,
            "firstname": first,
            "lastname": last,
            "company": payload.company,
            "message": "\n".join(f"{label}: {value}" for label, value in extras if value),
        }
        body = {"properties": {key: value for key, value in properties.items() if value}}
        response = self._request("POST", _CONTACTS, json=body)
        if response.status_code == 409:
            match = _EXISTING_ID.search(response.text)
            if match:
                return ExecutionResult(match.group(1), {"created": False})
        if response.status_code != 201:
            raise _status_error(response)
        return ExecutionResult(str(response.json()["id"]), {"created": True})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Archive the contact, but only if MailPilot created it."""
        if not result.response.get("created"):
            return
        response = self._request("DELETE", f"{_CONTACTS}/{result.external_ref}")
        if response.status_code not in (204, 404):
            raise _status_error(response)


def _status_error(response: httpx.Response) -> ExecutorError:
    return ExecutorError(
        f"HubSpot API error {response.status_code}",
        retryable=is_retryable_status(response.status_code),
    )
