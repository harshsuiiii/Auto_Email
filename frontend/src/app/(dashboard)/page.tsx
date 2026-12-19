"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, Empty, ErrorNote, PageTitle, Pager, RiskBadge } from "@/components/ui";
import { ACTION_LABELS, age, CATEGORY_LABELS, policyReasons } from "@/lib/format";
import type { ActionWithEmail, EmailSummary, Page } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const LIMIT = 50;
const REFRESH_MS = 15_000;

function Row({ item: { action, email } }: { item: ActionWithEmail }) {
  const reasons = policyReasons(action);
  return (
    <li className="grid gap-x-4 gap-y-1 py-3 sm:grid-cols-[1fr_auto]">
      <div className="min-w-0">
        <Link
          href={`/emails/${email.id}`}
          className="font-medium break-words underline-offset-2 hover:underline"
        >
          {ACTION_LABELS[action.action_type]}: {email.subject || "(no subject)"}
        </Link>
        <p className="text-sm break-words text-muted">
          {email.category ? CATEGORY_LABELS[email.category] : "Unclassified"} from{" "}
          {email.from_name ? `${email.from_name} <${email.from_address}>` : email.from_address}
        </p>
        {reasons.length > 0 && <p className="mt-1 text-sm break-words">{reasons.join(" · ")}</p>}
      </div>
      <div className="flex items-center gap-3 sm:flex-col sm:items-end sm:gap-1">
        <RiskBadge tier={action.risk_tier} />
        <span className="text-xs text-muted">{age(action.created_at)}</span>
      </div>
    </li>
  );
}

function Section({ title, status, empty }: { title: string; status: string; empty: string }) {
  const [offset, setOffset] = useState(0);
  const { data, error } = useResource<Page<ActionWithEmail>>(
    `/queue?status=${status}&limit=${LIMIT}&offset=${offset}`,
    REFRESH_MS,
  );
  return (
    <Card>
      <h2 className="font-medium">
        {title} {data && <span className="text-muted">({data.total})</span>}
      </h2>
      {error && <ErrorNote>{error}</ErrorNote>}
      {data && (
        <>
          {data.items.length ? (
            <ul className="mt-1 divide-y divide-line">
              {data.items.map((item) => (
                <Row key={item.action.id} item={item} />
              ))}
            </ul>
          ) : (
            <Empty>{empty}</Empty>
          )}
          <Pager offset={offset} limit={LIMIT} total={data.total} onChange={setOffset} />
        </>
      )}
    </Card>
  );
}

function ReviewSection() {
  const { data } = useResource<Page<EmailSummary>>("/emails?needs_review=true", REFRESH_MS);
  if (!data?.total) return null;
  return (
    <Card>
      <h2 className="font-medium">
        Emails to check <span className="text-muted">({data.total})</span>
      </h2>
      <ul className="mt-1 divide-y divide-line">
        {data.items.map((email) => (
          <li key={email.id} className="py-3">
            <Link
              href={`/emails/${email.id}`}
              className="font-medium break-words underline-offset-2 hover:underline"
            >
              {email.subject || "(no subject)"}
            </Link>
            <p className="text-sm break-words text-muted">
              {email.from_address} · {email.review_reasons.join(" · ")}
            </p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export default function QueuePage() {
  return (
    <>
      <PageTitle title="Queue">
        Nothing here runs until you decide. Open an item to see the email next to the proposal.
      </PageTitle>
      <div className="space-y-5">
        <Section title="Needs approval" status="pending_approval" empty="Nothing to approve." />
        <Section title="Blocked" status="blocked" empty="Nothing is blocked." />
        <Section title="Failed" status="failed" empty="No failures." />
        <ReviewSection />
      </div>
    </>
  );
}
