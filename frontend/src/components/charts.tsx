"use client";

import { useState } from "react";
import { CATEGORIES, CATEGORY_LABELS, shortDay, usd } from "@/lib/format";
import { niceTicks } from "@/lib/scale";
import type { Category, Metrics } from "@/lib/types";
import { Card, Empty } from "./ui";

const COLORS: Record<Category, string> = {
  invoice: "var(--series-1)",
  support_request: "var(--series-2)",
  meeting_request: "var(--series-3)",
  sales_lead: "var(--series-4)",
  other: "var(--series-5)",
};

const PLOT_HEIGHT = 180;

interface Part {
  key: string;
  label: string;
  value: number;
  color: string;
}

interface Column {
  day: string;
  parts: Part[];
  total: number;
}

/** Stacked daily columns with a tooltip on hover and focus, and a table view. */
function DailyColumns({
  title,
  columns,
  format,
  integers,
  legend,
}: {
  title: string;
  columns: Column[];
  format: (value: number) => string;
  integers: boolean;
  legend?: { label: string; color: string }[];
}) {
  const [active, setActive] = useState<number | null>(null);
  const ticks = niceTicks(Math.max(0, ...columns.map((c) => c.total)), integers);
  const top = ticks.at(-1) || 1;
  const labelEvery = Math.ceil(columns.length / 7);
  const shown = active === null ? undefined : columns[active];

  if (columns.every((column) => column.total === 0)) {
    return (
      <Card>
        <h2 className="font-medium">{title}</h2>
        <Empty>Nothing in this period.</Empty>
      </Card>
    );
  }

  return (
    <Card>
      <h2 className="font-medium">{title}</h2>
      {legend && (
        <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
          {legend.map((item) => (
            <li key={item.label} className="flex items-center gap-1.5">
              <span
                aria-hidden
                className="size-2.5 rounded-xs"
                style={{ background: item.color }}
              />
              {item.label}
            </li>
          ))}
        </ul>
      )}
      <div className="relative mt-5 flex" onPointerLeave={() => setActive(null)}>
        <div className="relative mr-2 w-12 text-right text-xs text-muted tabular-nums">
          {ticks.map((tick) => (
            <span
              key={tick}
              className="absolute right-0 translate-y-1/2"
              style={{ bottom: (tick / top) * PLOT_HEIGHT + 20 }}
            >
              {format(tick)}
            </span>
          ))}
        </div>
        <div className="relative min-w-0 flex-1">
          {ticks.map((tick) => (
            <div
              key={tick}
              aria-hidden
              className={`absolute inset-x-0 border-t ${tick === 0 ? "border-axis" : "border-line"}`}
              style={{ bottom: (tick / top) * PLOT_HEIGHT + 20 }}
            />
          ))}
          <div className="relative flex">
            {columns.map((column, index) => (
              <div
                key={column.day}
                role="img"
                tabIndex={0}
                aria-label={`${shortDay(column.day)}: ${format(column.total)}${column.parts.length > 1 ? ` (${column.parts.map((p) => `${p.label} ${format(p.value)}`).join(", ")})` : ""}`}
                className="flex-1"
                onPointerEnter={() => setActive(index)}
                onFocus={() => setActive(index)}
                onBlur={() => setActive(null)}
              >
                <div
                  className={`flex flex-col items-center justify-end ${active === index ? "brightness-110" : ""}`}
                  style={{ height: PLOT_HEIGHT }}
                >
                  {column.parts.toReversed().map((part, position) => (
                    <div
                      key={part.key}
                      className={`w-3/5 max-w-6 ${position === 0 ? "rounded-t" : "border-t-2 border-surface"}`}
                      style={{ height: (part.value / top) * PLOT_HEIGHT, background: part.color }}
                    />
                  ))}
                </div>
                <div className="h-5 pt-1 text-center text-xs whitespace-nowrap text-muted">
                  {index % labelEvery === 0 && shortDay(column.day)}
                </div>
              </div>
            ))}
          </div>
          {shown && active !== null && (
            <div
              className="pointer-events-none absolute top-0 z-10 min-w-36 rounded-md border border-line bg-surface p-2.5 text-xs shadow-md"
              style={
                active < columns.length / 2
                  ? { left: `${((active + 1) / columns.length) * 100}%` }
                  : { right: `${(1 - active / columns.length) * 100}%` }
              }
            >
              <p className="mb-1 text-muted">{shortDay(shown.day)}</p>
              {shown.parts.length > 1 &&
                shown.parts.map((part) => (
                  <p key={part.key} className="flex items-center gap-2 whitespace-nowrap">
                    <span aria-hidden className="h-0.5 w-3" style={{ background: part.color }} />
                    <span className="font-semibold">{format(part.value)}</span>
                    <span className="text-muted">{part.label}</span>
                  </p>
                ))}
              <p className="whitespace-nowrap">
                <span className="font-semibold">{format(shown.total)}</span>{" "}
                <span className="text-muted">
                  {shown.parts.length === 1 && shown.parts[0] ? shown.parts[0].label : "total"}
                </span>
              </p>
            </div>
          )}
        </div>
      </div>
      <details className="mt-3 text-sm">
        <summary className="cursor-pointer text-muted">Show as table</summary>
        <div className="mt-2 max-h-72 overflow-auto">
          <table className="w-full text-left tabular-nums">
            <thead className="text-muted">
              <tr>
                <th className="py-1 pr-4 font-normal">Day</th>
                {legend?.map((item) => (
                  <th key={item.label} className="py-1 pr-4 font-normal">
                    {item.label}
                  </th>
                ))}
                <th className="py-1 font-normal">Total</th>
              </tr>
            </thead>
            <tbody>
              {columns.map((column) => (
                <tr key={column.day} className="border-t border-line">
                  <td className="py-1 pr-4">{shortDay(column.day)}</td>
                  {legend?.map((item) => (
                    <td key={item.label} className="py-1 pr-4">
                      {format(column.parts.find((p) => p.label === item.label)?.value ?? 0)}
                    </td>
                  ))}
                  <td className="py-1">{format(column.total)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </Card>
  );
}

export function VolumeChart({ metrics }: { metrics: Metrics }) {
  const columns = metrics.daily.map(({ day, emails }) => {
    const parts = CATEGORIES.filter((c) => emails[c]).map((c) => ({
      key: c,
      label: CATEGORY_LABELS[c],
      value: emails[c] ?? 0,
      color: COLORS[c],
    }));
    return { day, parts, total: parts.reduce((sum, part) => sum + part.value, 0) };
  });
  return (
    <DailyColumns
      title="Emails per day by category"
      columns={columns}
      format={String}
      integers
      legend={CATEGORIES.map((c) => ({ label: CATEGORY_LABELS[c], color: COLORS[c] }))}
    />
  );
}

export function CostChart({ metrics }: { metrics: Metrics }) {
  const columns = metrics.daily.map(({ day, cost_usd }) => ({
    day,
    total: cost_usd,
    parts: cost_usd
      ? [{ key: "cost", label: "LLM cost", value: cost_usd, color: "var(--series-1)" }]
      : [],
  }));
  return <DailyColumns title="LLM cost per day" columns={columns} format={usd} integers={false} />;
}

/** One bar split into parts: how actions were decided. */
export function DecisionBar({ metrics }: { metrics: Metrics }) {
  const parts = [
    { label: "Ran automatically", value: metrics.auto_executed, color: "var(--series-1)" },
    { label: "Approved", value: metrics.approved, color: "var(--series-2)" },
    { label: "Edited, then approved", value: metrics.edited, color: "var(--series-3)" },
    { label: "Rejected", value: metrics.rejected, color: "var(--series-4)" },
  ];
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  return (
    <Card>
      <h2 className="font-medium">How actions were decided</h2>
      <div aria-hidden className="mt-4 flex h-2 gap-0.5 overflow-hidden rounded-full bg-wash">
        {total > 0 &&
          parts
            .filter((part) => part.value > 0)
            .map((part) => (
              <div key={part.label} style={{ flexGrow: part.value, background: part.color }} />
            ))}
      </div>
      <dl className="mt-4 space-y-1.5 text-sm">
        {parts.map((part) => (
          <div key={part.label} className="flex items-center gap-2">
            <span aria-hidden className="size-2.5 rounded-xs" style={{ background: part.color }} />
            <dt className="text-muted">{part.label}</dt>
            <dd className="ml-auto tabular-nums">{part.value}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}
