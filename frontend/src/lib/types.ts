/** Mirrors backend/app/schemas/api.py. */

export type Category = "invoice" | "support_request" | "meeting_request" | "sales_lead" | "other";
export type RiskTier = "low" | "medium" | "high" | "blocked";
export type ActionStatus =
  | "pending_approval"
  | "auto_approved"
  | "approved"
  | "rejected"
  | "executing"
  | "executed"
  | "failed"
  | "undone"
  | "blocked";
export type EmailStatus = "new" | "processing" | "processed" | "failed" | "skipped";
export type ActionType =
  | "label_email"
  | "log_invoice_to_sheet"
  | "create_ticket"
  | "add_lead_to_crm"
  | "create_calendar_hold"
  | "create_reply_draft"
  | "no_action";
export type Actor = "system" | "llm" | "policy" | "user" | "executor";

export type PayloadValue = string | number | boolean | null | string[];
export type Payload = Record<string, PayloadValue>;

export interface Session {
  username: string;
  csrf_token: string;
}

export interface EmailSummary {
  id: string;
  from_address: string;
  from_name: string | null;
  sender_verified: boolean;
  subject: string;
  received_at: string;
  status: EmailStatus;
  needs_review: boolean;
  review_reasons: string[];
  category: Category | null;
  confidence: number | null;
}

export interface Action {
  id: string;
  email_id: string;
  action_type: ActionType;
  payload: Payload;
  locked_fields: string[];
  risk_tier: RiskTier;
  policy_rule_ids: string[];
  policy_reasons: string[];
  status: ActionStatus;
  created_at: string;
  updated_at: string;
  undo_until: string | null;
}

export interface ActionWithEmail {
  action: Action;
  email: EmailSummary;
}

export interface Page<T> {
  items: T[];
  total: number;
}

export interface Classification {
  category: Category;
  confidence: number;
  summary: string;
  extracted: Record<string, unknown>;
  field_confidences: Record<string, number>;
  evidence: Record<string, string[]>;
  evidence_failures: { field: string; reason: string }[];
  injection_suspected: boolean;
  injection_reasons: string[];
  reviewer_cleared: boolean;
  model: string;
  prompt_version: string;
  created_at: string;
}

export interface Execution {
  id: string;
  proposed_action_id: string;
  operation: "execute" | "undo";
  attempt: number;
  status: "success" | "failed";
  external_ref: string | null;
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface AuditEvent {
  id: number;
  occurred_at: string;
  actor: Actor;
  event_type: string;
  email_id: string | null;
  proposed_action_id: string | null;
  details: Record<string, unknown>;
}

export interface EmailDetail {
  email: EmailSummary;
  to_addresses: string[];
  body_text: string | null;
  attachment_text: string | null;
  attachments: { filename: string; size: number; skipped_reason: string | null }[];
  body_purged_at: string | null;
  error: string | null;
  classification: Classification | null;
  actions: Action[];
  executions: Execution[];
  audit: AuditEvent[];
}

export interface AuditPage {
  items: AuditEvent[];
  next_before_id: number | null;
}

export interface Metrics {
  days: number;
  emails_total: number;
  auto_executed: number;
  approved: number;
  edited: number;
  rejected: number;
  override_rate: number | null;
  failure_rate: number | null;
  avg_llm_latency_ms: number | null;
  total_cost_usd: number;
  cost_per_email_usd: number | null;
  daily: { day: string; emails: Partial<Record<Category, number>>; cost_usd: number }[];
}

export interface Alert {
  kind: string;
  message: string;
  since: string | null;
}

export interface PolicySettings {
  auto_execute_enabled: boolean;
  executor_mode: "mock" | "live";
  llm_provider: string;
  classify_model: string;
  draft_model: string;
  crm_backend: string;
  invoice_auto_limit: number;
  invoice_auto_currency: string;
  undo_window_hours: number;
  email_body_retention_days: number;
  alert_webhook_configured: boolean;
  base_tiers: Record<ActionType, RiskTier>;
  thresholds: Record<string, number>;
  financial_actions: ActionType[];
  allowed_when_injection_suspected: ActionType[];
  known_addresses: string[];
  known_domains: string[];
}
