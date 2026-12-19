"use client";

import Link from "next/link";
import { useState } from "react";
import {
  Card,
  Empty,
  ErrorNote,
  Field,
  inputClass,
  PageTitle,
  Pager,
  Refreshing,
  Select,
  WarningBadge,
} from "@/components/ui";
import { CATEGORIES, CATEGORY_LABELS, dateTime, humanize, percent } from "@/lib/format";
import type { Category, EmailStatus, EmailSummary, Page } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const LIMIT = 50;
const STATUSES: EmailStatus[] = ["new", "processing", "processed", "failed", "skipped"];

export default function EmailsPage() {
  const [category, setCategory] = useState<Category | "">("");
  const [status, setStatus] = useState<EmailStatus | "">("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);

  const params = new URLSearchParams({ limit: String(LIMIT), offset: String(offset) });
  if (category) params.set("category", category);
  if (status) params.set("status", status);
  if (search) params.set("q", search);
  const { data, error, loading } = useResource<Page<EmailSummary>>(`/emails?${params}`);

  function filter<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value);
      setOffset(0);
    };
  }

  return (
    <>
      <PageTitle title="Emails">Everything MailPilot has read, newest first.</PageTitle>
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Field label="Subject or sender">
          <input
            type="search"
            maxLength={200}
            className={inputClass}
            value={search}
            onChange={(event) => filter(setSearch)(event.target.value)}
          />
        </Field>
        <Select
          label="Category"
          value={category}
          onChange={filter(setCategory)}
          options={[["", "All"], ...CATEGORIES.map((c) => [c, CATEGORY_LABELS[c]] as const)]}
        />
        <Select
          label="Status"
          value={status}
          onChange={filter(setStatus)}
          options={[["", "All"], ...STATUSES.map((s) => [s, humanize(s)] as const)]}
        />
      </div>
      {error && <ErrorNote>{error}</ErrorNote>}
      {data && (
        <Refreshing busy={loading}>
          <Card>
            {data.items.length === 0 && <Empty>No emails match.</Empty>}
            <ul className="divide-y divide-line">
              {data.items.map((email) => (
                <li key={email.id} className="grid gap-x-4 gap-y-1 py-3 sm:grid-cols-[1fr_auto]">
                  <div className="min-w-0">
                    <Link
                      href={`/emails/${email.id}`}
                      className="font-medium break-words underline-offset-2 hover:underline"
                    >
                      {email.subject || "(no subject)"}
                    </Link>
                    <p className="text-sm break-words text-muted">
                      {email.from_name ?? email.from_address} · {dateTime(email.received_at)}
                    </p>
                  </div>
                  <div className="flex items-center gap-2 text-sm text-muted">
                    {email.needs_review && <WarningBadge>Check</WarningBadge>}
                    {email.category
                      ? `${CATEGORY_LABELS[email.category]} ${percent(email.confidence)}`
                      : humanize(email.status)}
                  </div>
                </li>
              ))}
            </ul>
          </Card>
          <Pager offset={offset} limit={LIMIT} total={data.total} onChange={setOffset} />
        </Refreshing>
      )}
    </>
  );
}
