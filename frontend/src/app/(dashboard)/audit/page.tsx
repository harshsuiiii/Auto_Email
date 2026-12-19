"use client";

import { useState } from "react";
import { AuditList } from "@/components/audit-list";
import {
  Button,
  Card,
  Empty,
  ErrorNote,
  Field,
  inputClass,
  PageTitle,
  Refreshing,
  Select,
} from "@/components/ui";
import type { Actor, AuditPage } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const TYPES = [
  ["", "All events"],
  ["email.", "Emails"],
  ["action.", "Actions"],
  ["policy.", "Policy decisions"],
  ["injection.", "Injection warnings"],
  ["evidence.", "Rejected evidence"],
  ["auth.", "Sign-ins"],
] as const;
const ACTORS: readonly (readonly [Actor | "", string])[] = [
  ["", "Anyone"],
  ["user", "User"],
  ["system", "System"],
  ["llm", "Model"],
  ["policy", "Policy"],
  ["executor", "Executor"],
];

/** Local midnight at the start of `day`, or of the day after it. */
function boundary(day: string, nextDay: boolean): string {
  const date = new Date(`${day}T00:00:00`);
  if (nextDay) date.setDate(date.getDate() + 1);
  return date.toISOString();
}

export default function AuditLogPage() {
  const [type, setType] = useState<(typeof TYPES)[number][0]>("");
  const [actor, setActor] = useState<Actor | "">("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  // The cursor of each page visited so far; the last one is on screen.
  const [cursors, setCursors] = useState<number[]>([]);

  const params = new URLSearchParams({ limit: "50" });
  const cursor = cursors.at(-1);
  if (type) params.set("event_type", type);
  if (actor) params.set("actor", actor);
  if (from) params.set("since", boundary(from, false));
  if (to) params.set("until", boundary(to, true));
  if (cursor !== undefined) params.set("before_id", String(cursor));
  const { data, error, loading } = useResource<AuditPage>(`/audit?${params}`);
  const next = data?.next_before_id;

  function filter<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value);
      setCursors([]);
    };
  }

  return (
    <>
      <PageTitle title="Audit log">
        Every step, in order. Entries cannot be changed or deleted.
      </PageTitle>
      <div className="mb-4 grid gap-3 sm:grid-cols-4">
        <Field label="From">
          <input
            type="date"
            className={inputClass}
            value={from}
            onChange={(event) => filter(setFrom)(event.target.value)}
          />
        </Field>
        <Field label="To">
          <input
            type="date"
            className={inputClass}
            value={to}
            onChange={(event) => filter(setTo)(event.target.value)}
          />
        </Field>
        <Select label="Event" value={type} options={TYPES} onChange={filter(setType)} />
        <Select label="Who" value={actor} options={ACTORS} onChange={filter(setActor)} />
      </div>
      {error && <ErrorNote>{error}</ErrorNote>}
      {data && (
        <Refreshing busy={loading}>
          <Card>
            {data.items.length ? (
              <AuditList events={data.items} linkEmails />
            ) : (
              <Empty>No events match.</Empty>
            )}
          </Card>
          <div className="mt-4 flex gap-3">
            <Button
              disabled={loading || cursors.length === 0}
              onClick={() => setCursors((all) => all.slice(0, -1))}
            >
              Newer
            </Button>
            <Button
              disabled={loading || !next}
              onClick={() => next && setCursors((all) => [...all, next])}
            >
              Older
            </Button>
          </div>
        </Refreshing>
      )}
    </>
  );
}
