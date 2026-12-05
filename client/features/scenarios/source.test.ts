import { describe, expect, it } from "vitest";
import type { ScenarioDryRun, VerdictStatus } from "@/lib/api/types";
import { criteriaCitedBy, describeSource, hasFailedDryRun } from "./source";

function dryRun(status: VerdictStatus): ScenarioDryRun {
  return {
    run_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9501",
    run_scenario_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9601",
    verdict: {
      status,
      tier: "code",
      confidence: null,
      reason: null,
      reason_code: null,
      skip_reason: null,
    },
  };
}

describe("describeSource", () => {
  it("lists the criteria a scenario proves", () => {
    expect(describeSource({ proves: ["AC-1", "AC-2"] })).toBe("Proves AC-1, AC-2");
  });

  it("says a scenario was written from the code when it cites nothing", () => {
    expect(describeSource({ from_code: true, proves: [] })).toBe("Written from the code");
    expect(describeSource({ from_code: true })).toBe("Written from the code");
    expect(describeSource({})).toBe("Written from the code");
  });

  it("ignores a proves value that is not a list of text", () => {
    expect(criteriaCitedBy({ proves: "AC-1" })).toEqual([]);
    expect(criteriaCitedBy({ proves: ["AC-1", 2, null] })).toEqual(["AC-1"]);
  });
});

describe("hasFailedDryRun", () => {
  it("is true when any dry run failed", () => {
    expect(hasFailedDryRun([dryRun("pass"), dryRun("fail")])).toBe(true);
  });

  it("is false when no dry run failed or none ran", () => {
    expect(hasFailedDryRun([dryRun("pass"), dryRun("flaky")])).toBe(false);
    expect(hasFailedDryRun([])).toBe(false);
  });
});
