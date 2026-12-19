"use client";

import Link from "next/link";
import { useState } from "react";
import { ActionCard } from "@/components/action-card";
import { Card, Empty, ErrorNote, PageTitle, Pager, Refreshing, Select } from "@/components/ui";
import { dateTime } from "@/lib/format";
import type { ActionWithEmail, Page } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const LIMIT = 20;
const WHO = [
  ["true", "Ran automatically"],
  ["false", "Decided by you"],
  ["", "Everything"],
] as const;
const STATUSES = [
  ["executed", "Done"],
  ["undone", "Undone"],
  ["rejected", "Rejected"],
  ["failed", "Failed"],
  ["", "Any status"],
] as const;

export default function ActivityPage() {
  const [automatic, setAutomatic] = useState<(typeof WHO)[number][0]>("true");
  const [status, setStatus] = useState<(typeof STATUSES)[number][0]>("executed");
  const [offset, setOffset] = useState(0);

  const params = new URLSearchParams({ limit: String(LIMIT), offset: String(offset) });
  if (automatic) params.set("automatic", automatic);
  if (status) params.set("status", status);
  const { data, error, loading, reload } = useResource<Page<ActionWithEmail>>(`/actions?${params}`);

  return (
    <>
      <PageTitle title="Activity">
        What MailPilot did. Finished actions can be undone for a limited time.
      </PageTitle>
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Select
          label="Who decided"
          value={automatic}
          options={WHO}
          onChange={(value) => {
            setAutomatic(value);
            setOffset(0);
          }}
        />
        <Select
          label="Status"
          value={status}
          options={STATUSES}
          onChange={(value) => {
            setStatus(value);
            setOffset(0);
          }}
        />
      </div>
      {error && <ErrorNote>{error}</ErrorNote>}
      {data && (
        <Refreshing busy={loading}>
          {data.items.length === 0 && (
            <Card>
              <Empty>Nothing yet.</Empty>
            </Card>
          )}
          <ul className="space-y-5">
            {data.items.map(({ action, email }) => (
              <li key={action.id}>
                <p className="mb-1.5 text-sm break-words text-muted">
                  {dateTime(action.updated_at)} ·{" "}
                  <Link className="text-accent underline" href={`/emails/${email.id}`}>
                    {email.subject || "(no subject)"}
                  </Link>
                </p>
                <ActionCard action={action} onChanged={reload} />
              </li>
            ))}
          </ul>
          <Pager offset={offset} limit={LIMIT} total={data.total} onChange={setOffset} />
        </Refreshing>
      )}
    </>
  );
}
