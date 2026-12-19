"""log_invoice_to_sheet: append one row to the configured Google Sheet."""

from __future__ import annotations

from typing import Any

from app.executors.base import (
    ExecutionContext,
    ExecutionResult,
    Executor,
    ExecutorError,
    google_errors,
)
from app.schemas.actions import InvoiceSheetPayload


def _row(payload: InvoiceSheetPayload, message_id: str, key: str) -> list[str]:
    """Ten columns, A to J. The last one holds the idempotency key."""

    def text(value: object) -> str:
        return "" if value is None else str(value)

    return [
        text(payload.vendor_name),
        text(payload.invoice_number),
        text(payload.amount),
        text(payload.currency),
        text(payload.invoice_date),
        text(payload.due_date),
        text(payload.gst_number),
        "; ".join(payload.line_items),
        message_id,
        key,
    ]


class SheetsExecutor(Executor[InvoiceSheetPayload]):
    """Finds its own rows by the key column, so retries and undo survive manual edits."""

    def __init__(self, service: Any) -> None:
        self._sheets = service.spreadsheets()

    def _find_row(self, sheet_id: str, tab_prefix: str, key: str) -> int | None:
        """Zero-based index of the row whose key column (J) equals `key`."""
        response = (
            self._sheets.values()
            .get(spreadsheetId=sheet_id, range=f"{tab_prefix}J1:J", majorDimension="ROWS")
            .execute()
        )
        for index, row in enumerate(response.get("values", [])):
            if row and row[0] == key:
                return index
        return None

    def execute(self, ctx: ExecutionContext, payload: InvoiceSheetPayload) -> ExecutionResult:
        """Append the row unless an earlier attempt already did."""
        if not payload.sheet_id:
            raise ExecutorError("INVOICE_SHEET_ID is not configured", retryable=False)
        key = ctx.idempotency_key
        details = {"sheet_id": payload.sheet_id, "sheet_range": payload.sheet_range}
        with google_errors("Sheets"):
            if self._find_row(payload.sheet_id, _tab_prefix(payload.sheet_range), key) is not None:
                return ExecutionResult(key, {**details, "reused": True})
            response = (
                self._sheets.values()
                .append(
                    spreadsheetId=payload.sheet_id,
                    range=payload.sheet_range,
                    # RAW keeps "=IMPORTXML(...)" in a vendor name as text, not a formula.
                    valueInputOption="RAW",
                    insertDataOption="INSERT_ROWS",
                    body={"values": [_row(payload, ctx.gmail_message_id, key)]},
                )
                .execute()
            )
        updated = response.get("updates", {}).get("updatedRange", "")
        return ExecutionResult(key, {**details, "updated_range": updated})

    def undo(self, ctx: ExecutionContext, result: ExecutionResult) -> None:
        """Delete the row, located by key because rows may have moved."""
        sheet_id = result.response["sheet_id"]
        prefix = _tab_prefix(result.response["sheet_range"])
        with google_errors("Sheets"):
            row = self._find_row(sheet_id, prefix, result.external_ref)
            if row is None:
                return
            title = prefix.rstrip("!").strip("'")
            meta = self._sheets.get(spreadsheetId=sheet_id, fields="sheets.properties").execute()
            tabs = [tab["properties"] for tab in meta["sheets"]]
            tab = next((t for t in tabs if t["title"] == title), None) if title else tabs[0]
            if tab is None:
                raise ExecutorError(f"sheet tab {title!r} no longer exists", retryable=False)
            rows = {
                "sheetId": tab["sheetId"],
                "dimension": "ROWS",
                "startIndex": row,
                "endIndex": row + 1,
            }
            self._sheets.batchUpdate(
                spreadsheetId=sheet_id, body={"requests": [{"deleteDimension": {"range": rows}}]}
            ).execute()


def _tab_prefix(sheet_range: str) -> str:
    """ "Invoices!A:J" -> "Invoices!"; a range without a tab name gives an empty string."""
    tab, separator, _ = sheet_range.rpartition("!")
    return f"{tab}{separator}"
