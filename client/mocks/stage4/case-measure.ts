import type { CaseFailure, CaseMeasure } from "@/lib/api/types";

const CASES_TOTAL = 500;
const CASES_FAILING_TOTAL = 80;
const CASES_SHOWN = 20;
const MIN_RATE = 0.95;
const FAILING_STRIDE = 6;

const REASONS = [
  "The quoted total was 18.50 higher than expected",
  "The city tax was missing from the total",
  "The answer named a room type that does not exist",
] as const;

function failingCase(position: number): CaseFailure {
  const index = position * FAILING_STRIDE + 1;
  return {
    index,
    case: {
      room: `${100 + (index % 40)}`,
      nights: `${1 + (index % 7)}`,
      guests: `${1 + (index % 3)}`,
    },
    reason: REASONS[position % REASONS.length] ?? REASONS[0],
  };
}

export function buildCaseMeasure(): CaseMeasure {
  const passed = CASES_TOTAL - CASES_FAILING_TOTAL;
  return {
    total: CASES_TOTAL,
    passed,
    rate: passed / CASES_TOTAL,
    min_rate: MIN_RATE,
    failing: Array.from({ length: CASES_SHOWN }, (_, position) => failingCase(position)),
    failing_total: CASES_FAILING_TOTAL,
  };
}
