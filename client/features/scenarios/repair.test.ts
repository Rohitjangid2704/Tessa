import { describe, expect, it } from "vitest";
import type { ScenarioSummary } from "@/lib/api/types";
import { REPAIRED_FROM_FIXTURE, asRepaired } from "@/mocks/fixtures/repair";
import { repairedFromOf, repairedItems } from "./repair";

const NOW = "2026-11-18T09:00:00.000Z";

function summary(id: string, provenance: ScenarioSummary["provenance"] = null): ScenarioSummary {
  return {
    id,
    target_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9001",
    bundle_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9101",
    feature_id: "auth.login.staff",
    cell_id: null,
    title: `Scenario ${id}`,
    family: "auth",
    origin: "authored",
    status: "in_review",
    version: 1,
    synthetic: false,
    broken_requirement: false,
    in_shadow: false,
    shadow_passes: 0,
    validation: { valid: true, errors: [], warnings: [] },
    provenance,
    created_at: NOW,
    updated_at: NOW,
  };
}

describe("repairedFromOf", () => {
  it("reads the mark Tessa saved with the scenario", () => {
    expect(repairedFromOf({ authored_key: "a", repaired_from: REPAIRED_FROM_FIXTURE })).toEqual(
      REPAIRED_FROM_FIXTURE,
    );
  });

  it("accepts a mark without a reason", () => {
    const mark = { ...REPAIRED_FROM_FIXTURE, reason: undefined };
    expect(repairedFromOf({ repaired_from: mark })?.selector).toBe("selector=#send-message");
    expect(repairedFromOf({ repaired_from: { ...mark, reason: null } })?.reason).toBeNull();
  });

  it.each([
    ["no provenance", null],
    ["a provenance without the mark", { authored_key: "a" }],
    ["a mark that is not an object", { repaired_from: "yes" }],
    [
      "a mark without a locator",
      { repaired_from: { ...REPAIRED_FROM_FIXTURE, selector: undefined } },
    ],
    [
      "a mark with a negative step",
      { repaired_from: { ...REPAIRED_FROM_FIXTURE, step_index: -1 } },
    ],
  ])("finds nothing in %s", (_label, provenance) => {
    expect(repairedFromOf(provenance)).toBeNull();
  });
});

describe("repairedItems", () => {
  const plain = summary("a");
  const repaired = asRepaired(summary("b", { authored_key: "b" }));

  it("keeps every scenario unless only repaired ones are wanted", () => {
    expect(repairedItems([plain, repaired], undefined)).toEqual([plain, repaired]);
    expect(repairedItems([plain, repaired], false)).toEqual([plain, repaired]);
  });

  it("keeps only the repaired scenarios when asked", () => {
    expect(repairedItems([plain, repaired], true)).toEqual([repaired]);
    expect(repairedItems([plain], true)).toEqual([]);
  });
});
