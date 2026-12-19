"use client";

import { useState } from "react";
import { CostChart, DecisionBar, VolumeChart } from "@/components/charts";
import { Card, ErrorNote, PageTitle, Refreshing, Select } from "@/components/ui";
import { percent, usd } from "@/lib/format";
import type { Metrics } from "@/lib/types";
import { useResource } from "@/lib/use-resource";

const RANGES = [
  ["7", "Last 7 days"],
  ["30", "Last 30 days"],
] as const;

function Tile({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <Card>
      <p className="text-sm text-muted">{label}</p>
      <p className="mt-1 text-2xl font-semibold">{value}</p>
      <p className="mt-1 text-xs text-muted">{note}</p>
    </Card>
  );
}

export default function MetricsPage() {
  const [days, setDays] = useState<(typeof RANGES)[number][0]>("7");
  const { data, error, loading } = useResource<Metrics>(`/metrics?days=${days}`);
  const latency = data?.avg_llm_latency_ms;

  return (
    <>
      <PageTitle title="Metrics" />
      <div className="mb-4 max-w-52">
        <Select label="Period" value={days} options={RANGES} onChange={setDays} />
      </div>
      {error && <ErrorNote>{error}</ErrorNote>}
      {data && (
        <Refreshing busy={loading}>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-3">
            <Tile label="Emails" value={data.emails_total.toLocaleString()} note="received" />
            <Tile
              label="Override rate"
              value={percent(data.override_rate)}
              note="of your decisions were edits or rejections"
            />
            <Tile
              label="Failure rate"
              value={percent(data.failure_rate)}
              note="of actions that ran"
            />
            <Tile
              label="Model response time"
              value={latency == null ? "–" : `${(latency / 1000).toFixed(1)} s`}
              note="average per call"
            />
            <Tile label="LLM cost" value={usd(data.total_cost_usd)} note="in this period" />
            <Tile label="Cost per email" value={usd(data.cost_per_email_usd)} note="average" />
          </div>
          <div className="mt-5 grid items-start gap-5 lg:grid-cols-[2fr_1fr]">
            <VolumeChart metrics={data} />
            <DecisionBar metrics={data} />
            <CostChart metrics={data} />
          </div>
        </Refreshing>
      )}
    </>
  );
}
