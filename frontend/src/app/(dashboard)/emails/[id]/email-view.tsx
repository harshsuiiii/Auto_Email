"use client";

import Link from "next/link";
import { useState } from "react";
import { ActionCard } from "@/components/action-card";
import { AuditList } from "@/components/audit-list";
import { EvidenceText } from "@/components/evidence-text";
import { Button, Card, Empty, ErrorNote, Select, WarningBadge } from "@/components/ui";
import { post } from "@/lib/api";
import {
  ACTION_LABELS,
  CATEGORIES,
  CATEGORY_LABELS,
  dateTime,
  humanize,
  percent,
  showValue,
} from "@/lib/format";
import type { ActionStatus, Category, Classification, EmailDetail } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const POLL_MS = 2_000;
const IN_PROGRESS: ActionStatus[] = ["approved", "auto_approved", "executing"];

function isWorking({ email, actions }: EmailDetail): boolean {
  return (
    email.status === "new" ||
    email.status === "processing" ||
    actions.some((action) => IN_PROGRESS.includes(action.status))
  );
}

/** Reads the email, polling while the workers still have something to do for it. */
export function EmailView({ id }: { id: string }) {
  const [poll, setPoll] = useState(true);
  const { data, error, reload } = useResource<EmailDetail>(
    `/emails/${encodeURIComponent(id)}`,
    poll ? POLL_MS : undefined,
  );
  const working = data !== null && isWorking(data);
  if (data && poll !== working) setPoll(working);

  if (!data) return error ? <ErrorNote>{error}</ErrorNote> : <Empty>Loading…</Empty>;
  const { email, classification } = data;
  const evidence = classification?.evidence ?? {};

  return (
    <>
      <Link href="/" className="text-sm text-accent underline">
        Back to queue
      </Link>
      <h1 className="mt-2 mb-1 text-xl font-semibold break-words">
        {email.subject || "(no subject)"}
      </h1>
      <p className="mb-5 text-sm break-words text-muted">
        {email.from_name && `${email.from_name} `}&lt;{email.from_address}&gt; ·{" "}
        {email.sender_verified ? "sender verified by Gmail" : "sender not verified"} ·{" "}
        {dateTime(email.received_at)}
      </p>
      {error && <ErrorNote>{error}</ErrorNote>}
      {data.error && <ErrorNote>Processing failed: {data.error}</ErrorNote>}

      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Card className="lg:sticky lg:top-5 lg:max-h-[calc(100dvh-2.5rem)] lg:overflow-y-auto">
          <h2 className="mb-3 font-medium">Original email</h2>
          {data.body_purged_at ? (
            <Empty>
              The text was deleted on {dateTime(data.body_purged_at)} (retention policy).
            </Empty>
          ) : (
            <EvidenceText text={data.body_text ?? ""} evidence={evidence} />
          )}
          {data.attachments.length > 0 && (
            <>
              <h3 className="mt-5 mb-1 text-sm font-medium">Attachments</h3>
              <ul className="text-sm text-muted">
                {data.attachments.map((file, index) => (
                  <li key={index} className="break-words">
                    {file.filename}
                    {file.skipped_reason && ` (not read: ${file.skipped_reason})`}
                  </li>
                ))}
              </ul>
            </>
          )}
          {data.attachment_text && (
            <div className="mt-3 border-t border-line pt-3">
              <EvidenceText text={data.attachment_text} evidence={evidence} />
            </div>
          )}
        </Card>

        <div className="space-y-5">
          {classification ? (
            <ClassificationCard classification={classification} />
          ) : (
            <Card>
              <Empty>
                {email.status === "failed" ? "Not classified." : "Waiting to be processed…"}
              </Empty>
            </Card>
          )}
          {data.actions.map((action) => (
            <ActionCard key={action.id} action={action} onChanged={reload} />
          ))}
          {!working && <ReviewTools detail={data} onChanged={reload} />}
        </div>
      </div>

      <Card className="mt-5">
        <h2 className="mb-1 font-medium">Timeline</h2>
        {data.executions.some((run) => run.error) && (
          <ul className="text-sm">
            {data.executions
              .filter((run) => run.error)
              .map((run) => {
                const action = data.actions.find((a) => a.id === run.proposed_action_id);
                return (
                  <li key={run.id}>
                    {action && ACTION_LABELS[action.action_type]}, {run.operation} attempt{" "}
                    {run.attempt}: {run.error}
                  </li>
                );
              })}
          </ul>
        )}
        <AuditList events={data.audit} />
      </Card>
    </>
  );
}

function ClassificationCard({ classification }: { classification: Classification }) {
  const fields = Object.entries(classification.extracted).filter(
    ([, value]) => value !== null && !(Array.isArray(value) && value.length === 0),
  );
  return (
    <Card>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="mr-auto font-medium">
          {CATEGORY_LABELS[classification.category]}{" "}
          <span className="text-muted">{percent(classification.confidence)} confident</span>
        </h2>
        {classification.injection_suspected && (
          <WarningBadge>
            {classification.reviewer_cleared ? "Injection warning cleared" : "Possible injection"}
          </WarningBadge>
        )}
      </div>
      <p className="text-sm break-words">{classification.summary}</p>
      {classification.injection_reasons.length > 0 && (
        <ul className="mt-2 list-disc pl-5 text-sm break-words">
          {classification.injection_reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      {fields.length > 0 && (
        <dl className="mt-3 grid grid-cols-[minmax(7rem,auto)_1fr_auto] gap-x-4 gap-y-1 text-sm">
          {fields.map(([name, value]) => (
            <div key={name} className="contents">
              <dt className="text-muted">{humanize(name)}</dt>
              <dd className="min-w-0 break-words">{showValue(value)}</dd>
              <dd className="text-right text-muted tabular-nums">
                {percent(classification.field_confidences[name] ?? null)}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {classification.evidence_failures.length > 0 && (
        <p className="mt-3 text-sm text-muted">
          Dropped because the email does not contain the quoted evidence:{" "}
          {classification.evidence_failures.map((failure) => humanize(failure.field)).join(", ")}
        </p>
      )}
    </Card>
  );
}

function ReviewTools({ detail, onChanged }: { detail: EmailDetail; onChanged: () => void }) {
  const { email, classification } = detail;
  const [category, setCategory] = useState<Category | "">("");
  const [clear, setClear] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(path: string, body: unknown) {
    setBusy(true);
    setError(null);
    try {
      await post(`/emails/${email.id}/${path}`, body);
      onChanged();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <h2 className="mb-1 font-medium">Something wrong?</h2>
      {email.needs_review && (
        <div className="mb-4 text-sm">
          <p className="break-words">Flagged for a check: {email.review_reasons.join(" · ")}</p>
          <Button className="mt-2" disabled={busy} onClick={() => run("reviewed", {})}>
            Mark as checked
          </Button>
        </div>
      )}
      {!detail.body_purged_at && (
        <>
          <p className="mb-3 text-sm text-muted">
            Process this email again. Actions that already ran are not repeated.
          </p>
          <Select
            label="Category"
            value={category}
            onChange={setCategory}
            options={[
              ["", "Let the model decide"],
              ...CATEGORIES.map((c) => [c, CATEGORY_LABELS[c]] as const),
            ]}
          />
          {classification?.injection_suspected && (
            <label className="mt-3 flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-1"
                checked={clear}
                onChange={(event) => setClear(event.target.checked)}
              />
              I have read this email and it is not an attack. Actions will still need approval.
            </label>
          )}
          <Button
            className="mt-3"
            disabled={busy}
            onClick={() => run("reprocess", { category: category || null, clear_injection: clear })}
          >
            Process again
          </Button>
        </>
      )}
      {error && <ErrorNote>{error}</ErrorNote>}
    </Card>
  );
}
