import type { Action, ActionStatus, ActionType, Category } from "./types";

/** Fixed order: it also fixes each category's chart color. */
export const CATEGORIES: Category[] = [
  "invoice",
  "support_request",
  "meeting_request",
  "sales_lead",
  "other",
];

export const CATEGORY_LABELS: Record<Category, string> = {
  invoice: "Invoice",
  support_request: "Support request",
  meeting_request: "Meeting request",
  sales_lead: "Sales lead",
  other: "Other",
};

export const ACTION_LABELS: Record<ActionType, string> = {
  label_email: "Label email",
  log_invoice_to_sheet: "Log invoice to sheet",
  create_ticket: "Create ticket",
  add_lead_to_crm: "Add lead to CRM",
  create_calendar_hold: "Create calendar hold",
  create_reply_draft: "Save reply draft",
  no_action: "No action",
};

export const STATUS_LABELS: Record<ActionStatus, string> = {
  pending_approval: "Needs approval",
  auto_approved: "Queued automatically",
  approved: "Approved",
  rejected: "Rejected",
  executing: "Running",
  executed: "Done",
  failed: "Failed",
  undone: "Undone",
  blocked: "Blocked",
};

/** Why policy chose this risk. The starting tier is only worth saying when no rule fired. */
export function policyReasons(action: Action): string[] {
  const reasons = action.policy_reasons.filter(
    (_, index) => !action.policy_rule_ids[index]?.startsWith("base."),
  );
  if (reasons.length === 0 && action.risk_tier !== "low") {
    return ["this kind of action always needs approval"];
  }
  return reasons;
}

/** "invoice_number" -> "Invoice number" */
export function humanize(name: string): string {
  const text = name.replaceAll("_", " ").replace(/^(gst|llm)\b/, (word) => word.toUpperCase());
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function age(iso: string, now: number = Date.now()): string {
  const minutes = Math.max(0, Math.floor((now - Date.parse(iso)) / 60_000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h`;
  return `${Math.floor(hours / 24)} days`;
}

export const dateTime = (iso: string): string =>
  new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

/** A calendar day, read as a plain date so the timezone cannot shift it. */
export const shortDay = (day: string): string =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });

export const percent = (value: number | null): string =>
  value === null ? "–" : `${Math.round(value * 100)}%`;

/** LLM costs are often fractions of a cent, so small amounts keep more digits. */
export function usd(value: number | null): string {
  if (value === null) return "–";
  if (value === 0) return "$0";
  return `$${value < 0.01 ? value.toPrecision(2) : value.toFixed(2)}`;
}

export function showValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "–";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "–";
  return String(value);
}
