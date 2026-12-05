import type { Scenario, ScenarioDryRun } from "@/lib/api/types";

export const WRITTEN_FROM_CODE = "Written from the code";

export function criteriaCitedBy(parsed: Scenario["parsed"]): string[] {
  const proves = parsed.proves;
  if (!Array.isArray(proves)) {
    return [];
  }
  return proves.filter((item): item is string => typeof item === "string");
}

export function describeSource(parsed: Scenario["parsed"]): string {
  const cited = criteriaCitedBy(parsed);
  return cited.length > 0 ? `Proves ${cited.join(", ")}` : WRITTEN_FROM_CODE;
}

export function hasFailedDryRun(dryRuns: readonly ScenarioDryRun[]): boolean {
  return dryRuns.some((dryRun) => dryRun.verdict.status === "fail");
}
