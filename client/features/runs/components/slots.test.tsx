import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StepInspector } from "@/features/steps/components/step-inspector";
import { parseStreamMessage, type KnownStreamEvent } from "@/features/streams/events";
import type { RunScenarioPage, RunScenarioSummary } from "@/lib/api/types";
import { MEMBER_USER } from "@/mocks/factories/users";
import { signInAs } from "@/tests/utils/api-session";
import { makeBrowserSession, makeRun, RUN_ID, serveRun } from "@/tests/utils/run-detail-fixtures";
import { renderWithStream } from "@/tests/utils/run-stream-harness";
import { screen, waitFor, within } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { FIXTURE_TIMESTAMP, knownEnvelope, tickEnvelope } from "@/tests/utils/stream-fixtures";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => ({
  ...(await import("@/tests/utils/fake-navigation")),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

const { EventLog } = await import("./event-log");
const { ScenarioList } = await import("./scenario-list");
const { SessionTiles } = await import("./session-tiles");
const { TileGrid } = await import("./tile-grid");

beforeEach(async () => {
  await signInAs(MEMBER_USER);
});

afterEach(() => {
  vi.restoreAllMocks();
});

function known(wire: ReturnType<typeof knownEnvelope>): KnownStreamEvent {
  const parsed = parseStreamMessage(wire);
  if (parsed.kind !== "known") {
    throw new Error("fixture is not a known event");
  }
  return parsed.event;
}

describe("EventLog slot", () => {
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(384);
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(640);
  });

  it("names its region and reports what the store holds", () => {
    renderWithStream(<EventLog runId={RUN_ID} />, {
      events: [known(tickEnvelope(1)), known(tickEnvelope(2))],
    });

    const region = screen.getByRole("region", { name: "Event log" });
    expect(region).toHaveTextContent("2 events loaded, last seq 2");
    const rows = within(
      within(region).getByRole("group", { name: "Run events, oldest first" }),
    ).getAllByRole("listitem");
    expect(rows.map((row) => row.getAttribute("data-seq"))).toEqual(["1", "2"]);
    expect(rows[0]).toHaveTextContent("Tick 1 of 3");
    expect(rows[1]).toHaveTextContent("Tick 2 of 3");
  });

  it("is honest about an empty log", () => {
    renderWithStream(<EventLog runId={RUN_ID} />);

    const region = screen.getByRole("region", { name: "Event log" });
    expect(region).toHaveTextContent("0 events loaded");
    expect(region).toHaveTextContent("No events yet. They appear here as the run progresses.");
    expect(within(region).queryByRole("listitem")).toBeNull();
  });
});

const PASSED = {
  status: "pass",
  tier: "code",
  confidence: 0.92,
  reason_code: null,
  reason: null,
  skip_reason: null,
} as const;

function runScenario(
  index: number,
  overrides: Partial<RunScenarioSummary> = {},
): RunScenarioSummary {
  return {
    id: `0198f6f2-7b00-7a00-9d00-00000000010${index}`,
    scenario_id: `0198f6f2-7b00-7a00-9d00-00000000020${index}`,
    title: `Smart Log read ${index}`,
    family: "smart_log",
    role: "manager",
    interface_id: "web",
    status: "finished",
    verdict: PASSED,
    attempts_total: 3,
    attempts_done: 3,
    duration_ms: 8400,
    ...overrides,
  };
}

function serveScenarios(items: RunScenarioSummary[], total: number = items.length): void {
  const page: RunScenarioPage = { items, next_cursor: null, total };
  server.use(http.get("*/api/v1/runs/:run_id/scenarios", () => HttpResponse.json(page)));
}

describe("ScenarioList slot", () => {
  it("names its region and lists the scenarios of the run with how many are loaded", async () => {
    serveScenarios([runScenario(1), runScenario(2, { role: "guest" })], 12);
    renderWithStream(<ScenarioList runId={RUN_ID} />, {
      state: {
        run: makeRun({
          counters: {
            scenarios_total: 12,
            scenarios_done: 5,
            pass: 4,
            fail: 1,
            flaky: 0,
            uncertain: 0,
            skipped: 0,
            steps_recorded: 30,
          },
        }),
      },
    });

    const region = screen.getByRole("region", { name: "Scenarios" });
    const list = await within(region).findByRole("list", { name: "Run scenarios" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((row) => row.getAttribute("data-run-scenario-id"))).toEqual([
      runScenario(1).id,
      runScenario(2).id,
    ]);
    expect(rows[0]).toHaveTextContent("Smart Log read 1");
    expect(rows[0]).toHaveTextContent("manager on web, smart_log");
    expect(rows[1]).toHaveTextContent("guest on web, smart_log");
    expect(region).toHaveTextContent("Showing 2 of 12 scenarios");
  });

  it("counts the uncertain scenarios of the cached run next to its name", async () => {
    serveScenarios([runScenario(1, { verdict: { ...PASSED, status: "uncertain" } })]);
    const { container } = renderWithStream(<ScenarioList runId={RUN_ID} />, {
      state: {
        run: makeRun({
          counters: {
            scenarios_total: 1,
            scenarios_done: 1,
            pass: 0,
            fail: 0,
            flaky: 0,
            uncertain: 1,
            skipped: 0,
            steps_recorded: 4,
          },
        }),
      },
    });

    expect(container.querySelector('[data-slot="uncertain-count"]')).toHaveTextContent(
      "1 uncertain",
    );
    await screen.findByRole("list", { name: "Run scenarios" });
  });

  it("says it is loading until the first page of scenarios arrives", async () => {
    serveScenarios([runScenario(1)]);
    renderWithStream(<ScenarioList runId={RUN_ID} />, { state: { run: undefined } });

    const region = screen.getByRole("region", { name: "Scenarios" });
    expect(region).toHaveTextContent("Loading scenarios");

    await within(region).findByRole("list", { name: "Run scenarios" });
    expect(region).not.toHaveTextContent("Loading scenarios");
  });

  it.each([
    ["planning", "The run is still preparing. Its scenarios appear here once planning finishes."],
    ["completed", "This run has no scenarios."],
  ] as const)("explains an empty list of a %s run", async (status, explanation) => {
    serveScenarios([]);
    renderWithStream(<ScenarioList runId={RUN_ID} />, { state: { run: makeRun({ status }) } });

    const region = screen.getByRole("region", { name: "Scenarios" });
    expect(await within(region).findByText("No scenarios yet")).toBeInTheDocument();
    expect(region).toHaveTextContent(explanation);
  });

  it("warns about scenarios that were left out on purpose", async () => {
    serveScenarios([
      runScenario(1),
      runScenario(2, {
        status: "skipped",
        verdict: {
          ...PASSED,
          status: "skipped",
          confidence: null,
          skip_reason: "production_blocked",
        },
      }),
    ]);
    renderWithStream(<ScenarioList runId={RUN_ID} />);

    const warning = await screen.findByText("Some scenarios were not run");
    expect(warning.closest('[data-slot="loud-skips"]')).toHaveTextContent(
      "Blocked on production: 1 scenario.",
    );
  });
});

describe("TileGrid slot", () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  });

  it("says there are no tiles yet while the run is queued", async () => {
    serveRun();
    renderWithStream(<TileGrid runId={RUN_ID} />, {
      state: { run: makeRun({ status: "queued" }) },
    });

    const region = screen.getByRole("region", { name: "Live tiles" });
    expect(
      await within(region).findByText("No tiles yet: the run has not started."),
    ).toBeInTheDocument();
  });

  it.each([
    ["running", false, "No browser session is open. API-only runs never show tiles."],
    ["completed", true, "This run opened no browser session, so there is nothing to show here."],
  ] as const)("explains why a %s run has no tiles", async (status, isTerminal, explanation) => {
    serveRun();
    renderWithStream(<TileGrid runId={RUN_ID} />, {
      state: { run: makeRun({ status }), isTerminal },
    });

    const region = screen.getByRole("region", { name: "Live tiles" });
    expect(await within(region).findByText(explanation)).toBeInTheDocument();
  });

  it("counts the browser sessions from the shared sessions query", async () => {
    serveRun({
      sessions: [
        makeBrowserSession(),
        makeBrowserSession({ id: "0198f6f2-8a11-7c33-8e02-19d0a5a7c9c0" }),
        makeBrowserSession({
          id: "0198f6f2-8a11-7c33-8e02-19d0a5a7c9c1",
          status: "ended",
          ended_at: FIXTURE_TIMESTAMP,
          has_recording: true,
        }),
      ],
    });
    renderWithStream(<TileGrid runId={RUN_ID} />);

    const region = screen.getByRole("region", { name: "Live tiles" });
    await waitFor(() => expect(region).toHaveTextContent("2 live, 1 ended"));
    const tiles = within(screen.getByRole("list", { name: "Browser session tiles" }));
    expect(tiles.getAllByRole("listitem")).toHaveLength(3);
    expect(region).toHaveTextContent("Session ended, recording saved");
  });
});

describe("SessionTiles slot", () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  });

  it("shows nothing for a run that opened no browser session", async () => {
    const { requests } = serveRun();
    const { queryClient } = renderWithStream(<SessionTiles runId={RUN_ID} />);

    await waitFor(() => expect(requests.sessions).toBeGreaterThan(0));
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    expect(screen.queryByRole("region", { name: "Live tiles" })).toBeNull();
  });

  it("shows the tile grid once the run has a browser session", async () => {
    serveRun({ sessions: [makeBrowserSession()] });
    renderWithStream(<SessionTiles runId={RUN_ID} />);

    const region = await screen.findByRole("region", { name: "Live tiles" });
    await waitFor(() => expect(region).toHaveTextContent("1 live, 0 ended"));
  });
});

describe("StepInspector slot", () => {
  it.each([
    ["drawer", 2],
    ["page", 1],
  ] as const)("keeps its name, props and landmark as the %s variant", async (variant, level) => {
    renderWithStream(<StepInspector stepId="step-1" variant={variant} />);

    const region = screen.getByRole("region", { name: "Step details" });
    expect(region).toHaveAttribute("data-variant", variant);
    expect(
      within(region).getByRole("heading", { name: "Step details", level }),
    ).toBeInTheDocument();
    expect(await within(region).findByRole("alert")).toHaveTextContent("Step not found");
  });
});
