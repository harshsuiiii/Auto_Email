"use client";

import { useState } from "react";
import { post } from "@/lib/api";
import { ACTION_LABELS, dateTime, policyReasons } from "@/lib/format";
import { changedFields } from "@/lib/payload";
import type { Action } from "@/lib/types";
import { PayloadForm, PayloadView } from "./payload";
import { Button, Card, ErrorNote, Field, inputClass, RiskBadge, StatusBadge } from "./ui";

type Mode = "view" | "edit" | "reject";

/** One proposed action with every decision that is possible in its current status. */
export function ActionCard({ action, onChanged }: { action: Action; onChanged: () => void }) {
  const [mode, setMode] = useState<Mode>("view");
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pending = action.status === "pending_approval";
  const reasons = policyReasons(action);
  const needsText = action.action_type === "create_reply_draft" && !action.payload.body;

  async function run(verb: string, body: unknown = {}) {
    setBusy(true);
    setError(null);
    try {
      await post(`/actions/${action.id}/${verb}`, body);
      close();
      onChanged();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  function close() {
    setMode("view");
    setInputs({});
    setComment("");
    setError(null);
  }

  return (
    <Card>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h3 className="mr-auto font-medium">{ACTION_LABELS[action.action_type]}</h3>
        {action.status !== "blocked" && <RiskBadge tier={action.risk_tier} />}
        <StatusBadge status={action.status} />
      </div>

      {mode === "edit" ? (
        <PayloadForm
          action={action}
          inputs={inputs}
          onChange={(name, text) => setInputs((all) => ({ ...all, [name]: text }))}
        />
      ) : (
        <PayloadView action={action} />
      )}

      {reasons.length > 0 && (
        <ul className="mt-3 list-disc space-y-0.5 pl-5 text-sm text-muted">
          {reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}

      {mode === "reject" && (
        <div className="mt-3">
          <Field label="Reason (optional)">
            <textarea
              rows={2}
              maxLength={2000}
              className={inputClass}
              value={comment}
              onChange={(event) => setComment(event.target.value)}
            />
          </Field>
        </div>
      )}

      {error && <ErrorNote>{error}</ErrorNote>}

      <div className="mt-4 flex flex-wrap items-center gap-2 empty:hidden">
        {mode === "view" && pending && (
          <>
            {!needsText && (
              <Button variant="primary" disabled={busy} onClick={() => run("approve")}>
                Approve
              </Button>
            )}
            <Button
              variant={needsText ? "primary" : "secondary"}
              disabled={busy}
              onClick={() => setMode("edit")}
            >
              {needsText ? "Write reply" : "Edit"}
            </Button>
          </>
        )}
        {mode === "view" && (pending || action.status === "blocked") && (
          <Button disabled={busy} onClick={() => setMode("reject")}>
            Reject
          </Button>
        )}
        {mode === "view" && action.status === "failed" && (
          <Button variant="primary" disabled={busy} onClick={() => run("retry")}>
            Retry
          </Button>
        )}
        {mode === "view" && action.undo_until && (
          <>
            <Button disabled={busy} onClick={() => run("undo")}>
              Undo
            </Button>
            <span className="text-xs text-muted">until {dateTime(action.undo_until)}</span>
          </>
        )}
        {mode === "edit" && (
          <Button
            variant="primary"
            disabled={busy}
            onClick={() => run("edit-approve", { payload: changedFields(action.payload, inputs) })}
          >
            Save and approve
          </Button>
        )}
        {mode === "reject" && (
          <Button
            variant="primary"
            disabled={busy}
            onClick={() => run("reject", { comment: comment.trim() || null })}
          >
            Confirm rejection
          </Button>
        )}
        {mode !== "view" && (
          <Button disabled={busy} onClick={close}>
            Cancel
          </Button>
        )}
      </div>
    </Card>
  );
}
