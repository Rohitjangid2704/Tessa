import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MEMBER_USER } from "@/mocks/factories/users";
import type { TraceabilityView as TraceabilityData } from "@/lib/api/types";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen, within } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { TraceabilityBody, TraceabilityView } from "./traceability-view";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const TARGET_ID = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9001";

const EMPTY_VIEW: TraceabilityData = {
  target_id: TARGET_ID,
  bundle_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9101",
  criteria: [],
  criteria_without_scenarios: [],
  scenarios_without_criteria: [],
  coverage: { cells_total: 0, cells_covered: 0, cells_proving_criteria: 0 },
};

beforeEach(async () => {
  resetLocation(`/targets/${TARGET_ID}/traceability`);
  await signInAs(MEMBER_USER);
});

describe("TraceabilityView", () => {
  it("shows the two coverage numbers at the top", async () => {
    renderWithProviders(<TraceabilityView targetId={TARGET_ID} />);

    expect(await screen.findByText("Cells covered: 9 of 24")).toBeInTheDocument();
    expect(
      screen.getByText("Cells covered by a scenario that proves a criterion: 4 of 24"),
    ).toBeInTheDocument();
  });

  it("lists each criterion with its origin, its scenarios and their last verdict", async () => {
    renderWithProviders(<TraceabilityView targetId={TARGET_ID} />);

    const list = await screen.findByRole("list", { name: "Acceptance criteria" });
    expect(within(list).getByText("Requirement REQ-12")).toBeInTheDocument();
    expect(within(list).getByText("User story US-7")).toBeInTheDocument();
    expect(within(list).getByText("Ticket GRACIE-142")).toBeInTheDocument();
    expect(within(list).getByText("Answer by Dana Reyes")).toBeInTheDocument();

    const first = list.querySelector('[data-criterion-id="AC-1"]');
    expect(first).not.toBeNull();
    const scenarios = within(first as HTMLElement).getByRole("list", {
      name: "Scenarios that prove AC-1",
    });
    expect(
      within(scenarios).getByRole("link", {
        name: "A guest asks for a towel and tracks the request",
      }),
    ).toBeInTheDocument();
    expect(within(scenarios).getByText("Pass")).toBeInTheDocument();
    expect(within(scenarios).queryByText("Broken requirement")).not.toBeInTheDocument();
  });

  it("marks a scenario that was accepted as a broken requirement", async () => {
    renderWithProviders(<TraceabilityView targetId={TARGET_ID} />);

    const list = await screen.findByRole("list", { name: "Acceptance criteria" });
    const broken = list.querySelector('[data-criterion-id="AC-3"]');
    expect(broken).not.toBeNull();
    expect(within(broken as HTMLElement).getByText("Broken requirement")).toBeInTheDocument();
    expect(within(broken as HTMLElement).getByText("Fail")).toBeInTheDocument();
  });

  it("lists the criteria with no scenario and the scenarios with no criterion", async () => {
    renderWithProviders(<TraceabilityView targetId={TARGET_ID} />);

    const without = await screen.findByRole("list", { name: "Criteria with no scenario" });
    expect(within(without).getByText("AC-4")).toBeInTheDocument();
    expect(
      within(without).getByText("A manager reads the occupancy of their own site only."),
    ).toBeInTheDocument();

    expect(
      screen.getByRole("heading", {
        name: "Scenarios with no criterion (written from the code)",
      }),
    ).toBeInTheDocument();
    const fromCode = screen.getByRole("list", { name: "Scenarios with no criterion" });
    expect(
      within(fromCode).getByRole("link", { name: "Staff login rejects an empty password" }),
    ).toBeInTheDocument();
  });

  it("asks for a bundle when the target has none", async () => {
    server.use(
      http.get("*/api/v1/targets/:target_id/traceability", () =>
        HttpResponse.json({ ...EMPTY_VIEW, bundle_id: null }),
      ),
    );
    renderWithProviders(<TraceabilityView targetId={TARGET_ID} />);

    expect(await screen.findByRole("heading", { name: "No bundle yet" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the bundles" })).toHaveAttribute(
      "href",
      `/targets/${TARGET_ID}/bundles`,
    );
  });

  it("says plainly when the request fails", async () => {
    server.use(
      http.get("*/api/v1/targets/:target_id/traceability", () =>
        HttpResponse.json(
          { error: { code: "internal_error", message: "boom", request_id: "req-9", details: [] } },
          { status: 500 },
        ),
      ),
    );
    renderWithProviders(<TraceabilityView targetId={TARGET_ID} />);

    expect(
      await screen.findByRole("heading", { name: "Could not load the traceability view" }),
    ).toBeInTheDocument();
  });
});

describe("TraceabilityBody", () => {
  it("explains an empty bundle and has nothing to list", () => {
    renderWithProviders(<TraceabilityBody view={EMPTY_VIEW} />);

    expect(screen.getByText(/has no acceptance criteria yet/)).toBeInTheDocument();
    expect(screen.getByText("Every criterion has a scenario.")).toBeInTheDocument();
    expect(screen.getByText("Every scenario proves a criterion.")).toBeInTheDocument();
    expect(screen.getByText("Cells covered: 0 of 0")).toBeInTheDocument();
  });

  it("says that a scenario has not run yet", () => {
    renderWithProviders(
      <TraceabilityBody
        view={{
          ...EMPTY_VIEW,
          scenarios_without_criteria: [
            {
              scenario_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9201",
              key: null,
              title: "Fresh scenario",
              status: "in_review",
              broken_requirement: false,
              last_verdict: null,
              last_run_id: null,
            },
          ],
        }}
      />,
    );

    expect(screen.getByRole("link", { name: "Fresh scenario" })).toBeInTheDocument();
    expect(screen.getByText("Not run yet")).toBeInTheDocument();
  });
});
