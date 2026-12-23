"use client";

import { dateTime } from "@/lib/format";
import type { Alert } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

/** Shown on every page while something is broken. It goes away by itself once that is fixed. */
export function Alerts() {
  const { data } = useResource<Alert[]>("/alerts", 60_000);
  if (!data?.length) return null;
  return (
    <div role="alert" className="mb-5 rounded-lg border border-critical bg-surface px-4 py-3">
      <h2 className="text-sm font-medium">Needs attention</h2>
      <ul className="mt-1 space-y-1 text-sm">
        {data.map((alert) => (
          <li key={alert.kind} className="break-words">
            {alert.message}
            {alert.since && <span className="text-muted"> Since {dateTime(alert.since)}.</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}
