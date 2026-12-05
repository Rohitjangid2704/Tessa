import type { ScenarioSummary } from "@/lib/api/types";

export const REPAIRED_RUN_ID = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9501";

export const REPAIRED_FROM_FIXTURE = {
  scenario_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9401",
  version: 1,
  run_id: REPAIRED_RUN_ID,
  step_index: 5,
  selector: "selector=#send-message",
  failure_code: "element_missing",
  reason: "the step did not complete: Timeout 15000ms exceeded.",
} as const;

export function asRepaired(summary: ScenarioSummary): ScenarioSummary {
  return {
    ...summary,
    version: summary.version + 1,
    provenance: { ...summary.provenance, repaired_from: { ...REPAIRED_FROM_FIXTURE } },
  };
}
