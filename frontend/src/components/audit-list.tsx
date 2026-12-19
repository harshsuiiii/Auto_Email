import Link from "next/link";
import { dateTime, humanize, showValue } from "@/lib/format";
import type { AuditEvent } from "@/lib/types";

function detailText(value: unknown): string {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? JSON.stringify(value)
    : showValue(value);
}

/** "action.attempt_failed" -> "Action: attempt failed" */
function eventLabel(type: string): string {
  const [subject = "", verb = ""] = type.split(".");
  return `${humanize(subject)}: ${verb.replaceAll("_", " ")}`;
}

export function AuditList({ events, linkEmails }: { events: AuditEvent[]; linkEmails?: boolean }) {
  return (
    <ol className="divide-y divide-line">
      {events.map((event) => {
        const details = Object.entries(event.details).filter(([, value]) => value !== null);
        return (
          <li
            key={event.id}
            className="grid gap-x-4 gap-y-1 py-2.5 text-sm sm:grid-cols-[11rem_1fr]"
          >
            <time dateTime={event.occurred_at} className="text-muted tabular-nums">
              {dateTime(event.occurred_at)}
            </time>
            <div className="min-w-0">
              <p>
                <span className="font-medium">{eventLabel(event.event_type)}</span>{" "}
                <span className="text-muted">by {event.actor}</span>
                {linkEmails && event.email_id && (
                  <>
                    {" · "}
                    <Link className="text-accent underline" href={`/emails/${event.email_id}`}>
                      open email
                    </Link>
                  </>
                )}
              </p>
              {details.length > 0 && (
                <p className="text-xs break-words text-muted">
                  {details
                    .map(([name, value]) => `${humanize(name)}: ${detailText(value)}`)
                    .join(" · ")}
                </p>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
