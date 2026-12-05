import { http, HttpResponse } from "msw";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Scenario, ScenarioProvenance, ScenarioSummary, VerdictStatus } from "@/lib/api/types";
import { MEMBER_USER } from "@/mocks/factories/users";
import { asRepaired } from "@/mocks/fixtures/repair";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen, userEvent, within } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { ReviewDetail } from "./review-detail";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const SCENARIO_ID = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9401";
const TARGET_ID = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9001";
const BUNDLE_ID = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9101";
const RUN_ID = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9501";
const NOW = "2026-10-02T09:15:00.000Z";
const MARK_LABEL = "The app breaks this requirement. Accept it as a broken requirement.";

const SUMMARY: ScenarioSummary = {
  id: SCENARIO_ID,
  target_id: TARGET_ID,
  bundle_id: BUNDLE_ID,
  feature_id: "smart_log.write.close_issue",
  cell_id: null,
  title: "Closing an issue records who closed it",
  family: "smart-log",
  origin: "authored",
  status: "in_review",
  version: 1,
  synthetic: false,
  broken_requirement: false,
  in_shadow: false,
  shadow_passes: 0,
  validation: { valid: true, errors: [], warnings: [] },
  provenance: null,
  created_at: NOW,
  updated_at: NOW,
};

function scenarioWith(parsed: Record<string, unknown>): Scenario {
  return { ...SUMMARY, yaml: "title: Closing an issue\n", parsed };
}

function provenanceWith(statuses: readonly VerdictStatus[]): ScenarioProvenance {
  return {
    bundle_id: BUNDLE_ID,
    bundle_version: 1,
    cell_id: null,
    created_at: NOW,
    dry_runs: statuses.map((status, index) => ({
      run_id: RUN_ID,
      run_scenario_id: `0198f6f2-4c2a-7d10-9c1e-6a4f0d3b96${String(index).padStart(2, "0")}`,
      verdict: {
        status,
        tier: "code",
        confidence: null,
        reason: null,
        reason_code: null,
        skip_reason: null,
      },
    })),
    finding_id: null,
    generator: null,
    prompt_issue_id: null,
    ticket_url: null,
  };
}

function serve(parsed: Record<string, unknown>, dryRuns: readonly VerdictStatus[]): void {
  server.use(
    http.get("*/api/v1/scenarios/:scenario_id", () => HttpResponse.json(scenarioWith(parsed))),
    http.get("*/api/v1/scenarios/:scenario_id/provenance", () =>
      HttpResponse.json(provenanceWith(dryRuns)),
    ),
  );
}

function Harness({
  canReview = true,
  onAccept,
}: {
  canReview?: boolean;
  onAccept: (broken: boolean, note: string) => void;
}) {
  const [broken, setBroken] = useState(false);
  const [note, setNote] = useState("");
  return (
    <ReviewDetail
      summary={SUMMARY}
      canReview={canReview}
      pendingDecision={null}
      error={null}
      brokenRequirement={broken}
      markNote={note}
      onBrokenRequirementChange={setBroken}
      onMarkNoteChange={setNote}
      onAccept={() => onAccept(broken, note)}
      onReject={vi.fn()}
    />
  );
}

beforeEach(async () => {
  resetLocation("/scenarios/review");
  await signInAs(MEMBER_USER);
});

describe("ReviewDetail source", () => {
  it("names the criteria a scenario proves", async () => {
    serve({ proves: ["AC-1", "AC-2"] }, ["pass", "pass"]);
    renderWithProviders(<Harness onAccept={vi.fn()} />);

    expect(await screen.findByText("Proves AC-1, AC-2")).toBeInTheDocument();
  });

  it("says when a scenario was written from the code", async () => {
    serve({ from_code: true, proves: [] }, ["pass", "pass"]);
    renderWithProviders(<Harness onAccept={vi.fn()} />);

    expect(await screen.findByText("Written from the code")).toBeInTheDocument();
  });
});

describe("ReviewDetail broken requirement mark", () => {
  it("offers the mark when the scenario cites criteria and a dry run failed", async () => {
    serve({ proves: ["AC-3"] }, ["fail", "fail"]);
    renderWithProviders(<Harness onAccept={vi.fn()} />);

    expect(await screen.findByRole("checkbox", { name: MARK_LABEL })).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled();
  });

  it("does not offer the mark when the dry runs passed", async () => {
    serve({ proves: ["AC-3"] }, ["pass", "pass"]);
    renderWithProviders(<Harness onAccept={vi.fn()} />);

    await screen.findByText("Proves AC-3");
    await screen.findByText("Dry run 2");
    expect(screen.queryByRole("checkbox", { name: MARK_LABEL })).not.toBeInTheDocument();
  });

  it("does not offer the mark for a scenario written from the code", async () => {
    serve({ from_code: true }, ["fail", "fail"]);
    renderWithProviders(<Harness onAccept={vi.fn()} />);

    await screen.findByText("Written from the code");
    await screen.findByText("Dry run 2");
    expect(screen.queryByRole("checkbox", { name: MARK_LABEL })).not.toBeInTheDocument();
  });

  it("does not offer the mark to a viewer", async () => {
    serve({ proves: ["AC-3"] }, ["fail", "fail"]);
    renderWithProviders(<Harness canReview={false} onAccept={vi.fn()} />);

    await screen.findByText("Proves AC-3");
    await screen.findByText("Dry run 2");
    expect(screen.queryByRole("checkbox", { name: MARK_LABEL })).not.toBeInTheDocument();
  });

  it("keeps Accept off until the note says what the app does wrong", async () => {
    const user = userEvent.setup();
    serve({ proves: ["AC-3"] }, ["fail", "fail"]);
    renderWithProviders(<Harness onAccept={vi.fn()} />);

    await user.click(await screen.findByRole("checkbox", { name: MARK_LABEL }));
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.getByText("A note is required with this mark.")).toBeInTheDocument();

    await user.type(
      screen.getByRole("textbox", { name: "What does the app do wrong?" }),
      "The sweep marks the request twice",
    );
    expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled();
  });

  it("accepts with the mark and the note", async () => {
    const user = userEvent.setup();
    const onAccept = vi.fn();
    serve({ proves: ["AC-3"] }, ["fail", "fail"]);
    renderWithProviders(<Harness onAccept={onAccept} />);

    await user.click(await screen.findByRole("checkbox", { name: MARK_LABEL }));
    await user.type(
      screen.getByRole("textbox", { name: "What does the app do wrong?" }),
      "The sweep marks the request twice",
    );
    await user.click(screen.getByRole("button", { name: "Accept" }));

    expect(onAccept).toHaveBeenCalledWith(true, "The sweep marks the request twice");
  });

  it("accepts without the mark when the box stays unticked", async () => {
    const user = userEvent.setup();
    const onAccept = vi.fn();
    serve({ proves: ["AC-3"] }, ["fail", "pass"]);
    renderWithProviders(<Harness onAccept={onAccept} />);

    await screen.findByRole("checkbox", { name: MARK_LABEL });
    await user.click(screen.getByRole("button", { name: "Accept" }));

    expect(onAccept).toHaveBeenCalledWith(false, "");
  });
});

describe("ReviewDetail repair mark", () => {
  function renderRepaired(summary: ScenarioSummary): void {
    serve({ proves: [] }, ["pass", "pass"]);
    renderWithProviders(
      <ReviewDetail
        summary={summary}
        canReview
        pendingDecision={null}
        error={null}
        brokenRequirement={false}
        markNote=""
        onBrokenRequirementChange={vi.fn()}
        onMarkNoteChange={vi.fn()}
        onAccept={vi.fn()}
        onReject={vi.fn()}
      />,
    );
  }

  it("shows the old locator, the step and the reason, and says a person must accept it", async () => {
    renderRepaired(asRepaired(SUMMARY));

    const note = await screen.findByRole("region", { name: "Repair" });
    expect(within(note).getByText("selector=#send-message")).toBeInTheDocument();
    expect(within(note).getByText(/Step 6 of/)).toBeInTheDocument();
    expect(
      within(note).getByText("the step did not complete: Timeout 15000ms exceeded."),
    ).toBeInTheDocument();
    expect(
      within(note).getByText(/A person must read the change and accept it/),
    ).toBeInTheDocument();
    expect(screen.getByText("Repaired")).toBeInTheDocument();
  });

  it("shows no mark for a scenario that was not repaired", async () => {
    renderRepaired(SUMMARY);

    await screen.findByText("Dry run 2");
    expect(screen.queryByText("Repaired")).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Repair" })).not.toBeInTheDocument();
  });

  it("still leaves the decision to a person", async () => {
    renderRepaired(asRepaired(SUMMARY));

    await screen.findByRole("region", { name: "Repair" });
    expect(screen.getByRole("button", { name: "Accept" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled();
  });
});
