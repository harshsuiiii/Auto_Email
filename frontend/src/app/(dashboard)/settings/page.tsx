"use client";

import type { ReactNode } from "react";
import { Card, Empty, ErrorNote, PageTitle, RiskBadge } from "@/components/ui";
import { ACTION_LABELS, humanize } from "@/lib/format";
import type { ActionType, PolicySettings } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

function Rows({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="divide-y divide-line text-sm">
      {rows.map(([label, value]) => (
        <div key={label} className="flex flex-wrap justify-between gap-x-6 gap-y-1 py-2">
          <dt className="text-muted">{label}</dt>
          <dd className="break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const names = (actions: ActionType[]) => actions.map((a) => ACTION_LABELS[a]).join(", ") || "None";

export default function SettingsPage() {
  const { data, error } = useResource<PolicySettings>("/settings/policy");
  return (
    <>
      <PageTitle title="Settings">
        Read-only. Change these in the server&apos;s environment and policy files, then restart.
      </PageTitle>
      {error && <ErrorNote>{error}</ErrorNote>}
      {data && (
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <Card>
            <h2 className="mb-1 font-medium">Runtime</h2>
            <Rows
              rows={[
                [
                  "Automatic actions (kill switch)",
                  data.auto_execute_enabled ? "On" : "Off, everything needs approval",
                ],
                [
                  "Executors",
                  data.executor_mode === "live" ? "Live" : "Mock, no external system is touched",
                ],
                ["LLM provider", data.llm_provider],
                ["Classification model", data.classify_model],
                ["Draft model", data.draft_model],
                ["CRM", data.crm_backend],
                ["Undo window", `${data.undo_window_hours} hours`],
                ["Alert webhook", data.alert_webhook_configured ? "On" : "Off, dashboard only"],
                ["Email text kept for", `${data.email_body_retention_days} days`],
              ]}
            />
          </Card>
          <Card>
            <h2 className="mb-1 font-medium">Starting risk per action</h2>
            <p className="text-sm text-muted">Rules below can raise the risk, never lower it.</p>
            <Rows
              rows={Object.entries(data.base_tiers).map(([action, tier]) => [
                ACTION_LABELS[action as ActionType],
                <RiskBadge key={action} tier={tier} />,
              ])}
            />
          </Card>
          <Card>
            <h2 className="mb-1 font-medium">Rules</h2>
            <Rows
              rows={[
                [
                  "Automatic invoice limit",
                  `${data.invoice_auto_currency} ${data.invoice_auto_limit.toLocaleString()}`,
                ],
                ...Object.entries(data.thresholds).map(([name, value]): [string, ReactNode] => [
                  humanize(name),
                  value,
                ]),
                ["Financial actions", names(data.financial_actions)],
                [
                  "Allowed when injection is suspected",
                  names(data.allowed_when_injection_suspected),
                ],
              ]}
            />
          </Card>
          <Card>
            <h2 className="mb-1 font-medium">Known senders</h2>
            {data.known_addresses.length + data.known_domains.length === 0 ? (
              <Empty>None configured.</Empty>
            ) : (
              <ul className="text-sm">
                {[...data.known_domains.map((d) => `Anyone at ${d}`), ...data.known_addresses].map(
                  (entry) => (
                    <li key={entry} className="py-1 break-words">
                      {entry}
                    </li>
                  ),
                )}
              </ul>
            )}
          </Card>
        </div>
      )}
    </>
  );
}
