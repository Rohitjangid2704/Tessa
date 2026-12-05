import { describe, expect, it } from "vitest";
import {
  buildStatusUpdate,
  formatWaiverDate,
  waiverDateAhead,
  waiverDateOf,
  waiverDateProblem,
  waiverHasExpired,
  waiverTimestamp,
} from "./detail-schemas";

const NOW = Date.UTC(2026, 10, 18, 9, 0);

describe("waiver dates", () => {
  it("counts days ahead in UTC", () => {
    expect(waiverDateAhead(0, NOW)).toBe("2026-11-18");
    expect(waiverDateAhead(90, NOW)).toBe("2027-02-16");
  });

  it("accepts tomorrow up to 364 days ahead", () => {
    expect(waiverDateProblem(waiverDateAhead(1, NOW), NOW)).toBeNull();
    expect(waiverDateProblem(waiverDateAhead(364, NOW), NOW)).toBeNull();
  });

  it.each([
    waiverDateAhead(0, NOW),
    waiverDateAhead(-3, NOW),
    waiverDateAhead(365, NOW),
    "",
    "next week",
  ])("refuses %s", (date) => {
    expect(waiverDateProblem(date, NOW)).not.toBeNull();
  });

  it("ends the chosen day in UTC and reads the day back", () => {
    const timestamp = waiverTimestamp("2027-02-16");
    expect(timestamp).toBe("2027-02-16T23:59:59.000Z");
    expect(waiverDateOf(timestamp)).toBe("2027-02-16");
    expect(formatWaiverDate(timestamp)).toBe("16 Feb 2027");
  });

  it("treats a missing or past end as expired", () => {
    expect(waiverHasExpired(null, NOW)).toBe(true);
    expect(waiverHasExpired(undefined, NOW)).toBe(true);
    expect(waiverHasExpired("2026-11-17T23:59:59.000Z", NOW)).toBe(true);
    expect(waiverHasExpired("2026-11-19T23:59:59.000Z", NOW)).toBe(false);
  });

  it("sends the waiver end with a known-gap move", () => {
    expect(buildStatusUpdate("known_gap", " vendor bug ", "2027-02-16T23:59:59.000Z")).toEqual({
      status: "known_gap",
      known_gap_reason: "vendor bug",
      waiver_expires_at: "2027-02-16T23:59:59.000Z",
    });
    expect(buildStatusUpdate("triaged")).toEqual({ status: "triaged" });
  });
});
