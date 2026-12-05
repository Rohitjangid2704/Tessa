import type { CaseFailure, CaseMeasure } from "@/lib/api/types";

const PERCENT = 100;
const ALMOST_FULL_PERCENT = 99.9;
const DECIMALS = 10;

export function percentOf(value: number): number {
  const clamped = Math.min(1, Math.max(0, value));
  return Math.round(clamped * PERCENT * DECIMALS) / DECIMALS;
}

export function formatRate(value: number): string {
  const percent = percentOf(value);
  return `${percent >= PERCENT && value < 1 ? ALMOST_FULL_PERCENT : percent}%`;
}

export function measureHeadline(measure: CaseMeasure): string {
  return `${measure.passed} of ${measure.total} cases passed (${formatRate(measure.rate)})`;
}

export function meetsThreshold(measure: CaseMeasure): boolean | null {
  return measure.min_rate === null ? null : measure.rate >= measure.min_rate;
}

export function caseColumnsText(failure: CaseFailure): string {
  const pairs = Object.entries(failure.case).map(([key, value]) => `${key}=${value}`);
  return pairs.length === 0 ? "n/a" : pairs.join(", ");
}

export function casesNotShown(measure: CaseMeasure): number {
  return Math.max(measure.failing_total - measure.failing.length, 0);
}
