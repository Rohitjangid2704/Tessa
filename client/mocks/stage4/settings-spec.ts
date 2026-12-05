import type {
  BudgetSettings,
  Effort,
  EndpointSettings,
  ModelRole,
  PolicySettings,
  SecretName,
  ServiceName,
  ThresholdSettings,
} from "@/lib/api/types";

export const MODEL_ROLES = ["judge", "judge_tiebreak"] as const satisfies readonly ModelRole[];

export const EFFORTS = ["minimal", "low", "medium", "high"] as const satisfies readonly Effort[];

export const SECRET_NAMES = [
  "openai_api_key",
  "anthropic_api_key",
  "slack_webhook_url",
] as const satisfies readonly SecretName[];

export const TESTABLE_SERVICES = [
  "laya",
  "openai",
  "anthropic",
  "temporal",
  "slack",
] as const satisfies readonly ServiceName[];

export const ALL_SERVICES = TESTABLE_SERVICES;

export const MODEL_LEAVES = ["model", "effort", "max_usd", "timeout_seconds"] as const;

export type ModelLeaf = (typeof MODEL_LEAVES)[number];

export interface ModelDefaults {
  model: string;
  effort: Effort;
  max_usd: number;
  timeout_seconds: number;
}

export interface SettingsDefaults {
  models: Record<ModelRole, ModelDefaults>;
  thresholds: ThresholdSettings;
  endpoints: EndpointSettings;
  budgets: BudgetSettings;
  policies: PolicySettings;
}

export function createSettingsDefaults(): SettingsDefaults {
  return {
    models: {
      judge: { model: "gpt-5-mini", effort: "low", max_usd: 0.05, timeout_seconds: 60 },
      judge_tiebreak: {
        model: "claude-sonnet-5-5",
        effort: "low",
        max_usd: 0.05,
        timeout_seconds: 60,
      },
    },
    thresholds: { probe_confidence: 0.75, judge_escalate_below: 0.6, label_audit_rate: 0.05 },
    endpoints: { laya_url: "http://127.0.0.1:7006" },
    budgets: { default_max_usd: 5, default_max_minutes: 30, max_concurrency: 4 },
    policies: { flaky_quarantine_after: 3 },
  };
}

export const SETTINGS_GROUPS = [
  "models",
  "thresholds",
  "endpoints",
  "budgets",
  "notifications",
  "policies",
] as const;

export type SettingsGroupName = (typeof SETTINGS_GROUPS)[number];

export const MODEL_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._:/-]*$/;
export const MODEL_MAX_LENGTH = 200;
export const URL_MAX_LENGTH = 2048;
