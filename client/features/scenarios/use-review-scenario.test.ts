import { describe, expect, it, vi } from "vitest";
import { buildReviewBody } from "./use-review-scenario";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

describe("buildReviewBody", () => {
  it("sends only the decision for a plain accept", () => {
    expect(buildReviewBody({ decision: "accept" })).toEqual({ decision: "accept" });
  });

  it("sends the mark and the note when a broken requirement is accepted", () => {
    expect(
      buildReviewBody({ decision: "accept", note: "Marks twice", brokenRequirement: true }),
    ).toEqual({ decision: "accept", note: "Marks twice", broken_requirement: true });
  });

  it("drops a stray note on a plain accept", () => {
    expect(buildReviewBody({ decision: "accept", note: "ignored" })).toEqual({
      decision: "accept",
    });
  });

  it("sends the note of a rejection and never the mark", () => {
    expect(
      buildReviewBody({ decision: "reject", note: "Wrong role", brokenRequirement: true }),
    ).toEqual({ decision: "reject", note: "Wrong role" });
  });
});
