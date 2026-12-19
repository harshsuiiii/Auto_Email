import type { ButtonHTMLAttributes, ReactNode } from "react";
import { STATUS_LABELS } from "@/lib/format";
import type { ActionStatus, RiskTier } from "@/lib/types";

const BUTTONS = {
  primary: "bg-accent text-accent-ink border-transparent hover:opacity-90",
  secondary: "bg-surface text-ink border-axis hover:bg-wash",
};

export function Button({
  variant = "secondary",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: keyof typeof BUTTONS }) {
  return (
    <button
      type="button"
      className={`rounded-md border px-3 py-1.5 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50 ${BUTTONS[variant]} ${className}`}
      {...props}
    />
  );
}

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-lg border border-line bg-surface p-4 ${className}`}>
      {children}
    </section>
  );
}

export function PageTitle({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="mb-5">
      <h1 className="text-xl font-semibold">{title}</h1>
      {children && <p className="mt-1 text-sm text-muted">{children}</p>}
    </div>
  );
}

const TONES = {
  good: "bg-good",
  warning: "bg-warning",
  serious: "bg-serious",
  critical: "bg-critical",
  neutral: "bg-axis",
};
type Tone = keyof typeof TONES;

function Badge({ tone, icon, children }: { tone: Tone; icon: string; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-wash py-0.5 pr-2.5 pl-1 text-xs font-medium whitespace-nowrap">
      <span
        aria-hidden
        className={`grid size-4 place-items-center rounded-full text-[10px] leading-none font-bold ${TONES[tone]} ${tone === "critical" ? "text-white" : "text-[#0b0b0b]"}`}
      >
        {icon}
      </span>
      {children}
    </span>
  );
}

const RISK: Record<RiskTier, { tone: Tone; icon: string; label: string }> = {
  low: { tone: "good", icon: "✓", label: "Low risk" },
  medium: { tone: "warning", icon: "!", label: "Medium risk" },
  high: { tone: "serious", icon: "‼", label: "High risk" },
  blocked: { tone: "critical", icon: "×", label: "Blocked by policy" },
};

export function RiskBadge({ tier }: { tier: RiskTier }) {
  const { tone, icon, label } = RISK[tier];
  return (
    <Badge tone={tone} icon={icon}>
      {label}
    </Badge>
  );
}

const STATUS: Record<ActionStatus, { tone: Tone; icon: string }> = {
  pending_approval: { tone: "warning", icon: "?" },
  auto_approved: { tone: "neutral", icon: "…" },
  approved: { tone: "neutral", icon: "…" },
  executing: { tone: "neutral", icon: "…" },
  executed: { tone: "good", icon: "✓" },
  failed: { tone: "critical", icon: "!" },
  rejected: { tone: "neutral", icon: "–" },
  undone: { tone: "neutral", icon: "↶" },
  blocked: { tone: "critical", icon: "×" },
};

export function StatusBadge({ status }: { status: ActionStatus }) {
  return <Badge {...STATUS[status]}>{STATUS_LABELS[status]}</Badge>;
}

export function WarningBadge({ children }: { children: ReactNode }) {
  return (
    <Badge tone="critical" icon="!">
      {children}
    </Badge>
  );
}

export function ErrorNote({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="my-3 rounded-md border border-critical px-3 py-2 text-sm">
      {children}
    </p>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-6 text-center text-sm text-muted">{children}</p>;
}

/** Keeps the previous content on screen, dimmed, while new data loads. */
export function Refreshing({ busy, children }: { busy: boolean; children: ReactNode }) {
  return (
    <div aria-busy={busy} className={busy ? "opacity-60 transition-opacity delay-200" : ""}>
      {children}
    </div>
  );
}

export const inputClass =
  "w-full rounded-md border border-axis bg-surface px-2.5 py-1.5 text-sm text-ink";

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block text-sm">
      <span className="mb-1 block text-muted">{label}</span>
      {children}
    </label>
  );
}

export function Select<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: readonly (readonly [T, string])[];
  onChange: (value: T) => void;
}) {
  return (
    <Field label={label}>
      <select
        className={inputClass}
        value={value}
        onChange={(event) => onChange(event.target.value as T)}
      >
        {options.map(([option, text]) => (
          <option key={option} value={option}>
            {text}
          </option>
        ))}
      </select>
    </Field>
  );
}

export function Pager({
  offset,
  limit,
  total,
  onChange,
}: {
  offset: number;
  limit: number;
  total: number;
  onChange: (offset: number) => void;
}) {
  if (total <= limit && offset === 0) return null;
  return (
    <div className="mt-4 flex items-center gap-3 text-sm text-muted">
      <Button disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        Previous
      </Button>
      <span>
        {Math.min(offset + 1, total)}–{Math.min(offset + limit, total)} of {total}
      </span>
      <Button disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>
        Next
      </Button>
    </div>
  );
}
