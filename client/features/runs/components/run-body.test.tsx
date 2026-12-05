import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetLocation, trackHistory } from "@/tests/utils/fake-navigation";
import { makeRun, RUN_ID } from "@/tests/utils/run-detail-fixtures";
import { renderWithStream } from "@/tests/utils/run-stream-harness";
import { act, screen, userEvent, within } from "@/tests/utils/render";
import { FIXTURE_TIMESTAMP } from "@/tests/utils/stream-fixtures";
import type { RunBodySection } from "./run-body";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const { RunBody, RUN_BODY_SECTIONS, RUN_BODY_TABS_BELOW_PX, sectionsForKind } =
  await import("./run-body");

let history: ReturnType<typeof trackHistory>;

beforeEach(() => {
  history = trackHistory();
  resetLocation(`/runs/${RUN_ID}`);
});

afterEach(() => {
  history.restore();
  vi.unstubAllGlobals();
});

function stubViewport(initialMatches: boolean) {
  let matches = initialMatches;
  const listeners = new Set<() => void>();
  vi.stubGlobal("matchMedia", (query: string) => ({
    get matches() {
      return matches;
    },
    media: query,
    addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
    addListener: (listener: () => void) => listeners.add(listener),
    removeListener: (listener: () => void) => listeners.delete(listener),
  }));
  return {
    resize(next: boolean) {
      matches = next;
      for (const listener of [...listeners]) {
        listener();
      }
    },
  };
}

function Region({ name }: { name: string }) {
  return <section aria-label={name}>{name}</section>;
}

const TABBED_SECTIONS: readonly RunBodySection[] = [
  {
    id: "tiles",
    label: "Tiles",
    span: "full",
    tab: "live",
    render: () => <Region name="Live tiles" />,
  },
  {
    id: "events",
    label: "Events",
    span: "half",
    tab: "live",
    render: () => <Region name="Event log" />,
  },
  {
    id: "scenarios",
    label: "Scenarios",
    span: "half",
    tab: "scenarios",
    render: () => <Region name="Scenarios" />,
  },
  {
    id: "results",
    label: "Results",
    span: "full",
    tab: "results",
    render: () => <Region name="Results" />,
  },
];

const UNTABBED_SECTIONS: readonly RunBodySection[] = [
  { id: "tiles", label: "Tiles", span: "full", render: () => <Region name="Live tiles" /> },
  { id: "scenarios", label: "Scenarios", span: "half", render: () => <Region name="Scenarios" /> },
  { id: "events", label: "Events", span: "half", render: () => <Region name="Event log" /> },
];

function panel(tab: string): HTMLElement {
  const element = document.querySelector<HTMLElement>(`[data-tab-panel="${tab}"]`);
  if (element === null) {
    throw new Error(`the ${tab} panel is not rendered`);
  }
  return element;
}

describe("RunBody tabs", () => {
  it("opens on Live for a run that is going and puts every section in its tab", () => {
    renderWithStream(<RunBody runId={RUN_ID} sections={TABBED_SECTIONS} />, {
      state: { run: makeRun() },
    });

    const tabs = screen.getByRole("tablist", { name: "Run sections" });
    expect(
      within(tabs)
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual(["Live", "Scenarios", "Results"]);
    expect(screen.getByRole("tab", { name: "Live" })).toHaveAttribute("aria-selected", "true");
    expect(within(panel("live")).getByRole("region", { name: "Live tiles" })).toBeInTheDocument();
    expect(within(panel("live")).getByRole("region", { name: "Event log" })).toBeInTheDocument();
    expect(
      within(panel("scenarios")).getByRole("region", { name: "Scenarios", hidden: true }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Results", hidden: true })).toBeNull();
    expect(document.querySelector('[data-slot="run-body"]')).toHaveAttribute("data-layout", "tabs");
  });

  it("opens on Results for a run that had already finished", () => {
    renderWithStream(<RunBody runId={RUN_ID} sections={TABBED_SECTIONS} />, {
      state: {
        run: makeRun({ status: "completed", finished_at: FIXTURE_TIMESTAMP }),
        isTerminal: true,
        isLive: false,
      },
    });

    expect(screen.getByRole("tab", { name: "Results" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("region", { name: "Results" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Event log", hidden: true })).toBeInTheDocument();
  });

  it("opens on the tab named in the address", () => {
    resetLocation(`/runs/${RUN_ID}?tab=scenarios`);
    renderWithStream(<RunBody runId={RUN_ID} sections={TABBED_SECTIONS} />, {
      state: { run: makeRun() },
    });

    expect(screen.getByRole("tab", { name: "Scenarios" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("region", { name: "Scenarios" })).toBeInTheDocument();
  });

  it("writes the picked tab to the address, keeps Live mounted and mounts Results on demand", async () => {
    renderWithStream(<RunBody runId={RUN_ID} sections={TABBED_SECTIONS} />, {
      state: { run: makeRun() },
    });

    await userEvent.click(screen.getByRole("tab", { name: "Results" }));

    expect(history.calls.push).toEqual([`/runs/${RUN_ID}?tab=results`]);
    expect(screen.getByRole("tab", { name: "Results" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("region", { name: "Results" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Event log", hidden: true })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Live" }));

    expect(history.calls.push).toEqual([`/runs/${RUN_ID}?tab=results`, `/runs/${RUN_ID}?tab=live`]);
    expect(screen.getByRole("region", { name: "Event log" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Results", hidden: true })).toBeNull();
  });

  it("moves between tabs with the arrow keys", async () => {
    renderWithStream(<RunBody runId={RUN_ID} sections={TABBED_SECTIONS} />, {
      state: { run: makeRun() },
    });

    screen.getByRole("tab", { name: "Live" }).focus();
    await userEvent.keyboard("{ArrowRight}");

    expect(screen.getByRole("tab", { name: "Scenarios" })).toHaveFocus();
  });

  it("renders an added section in the tab it names", () => {
    const sections = [
      ...TABBED_SECTIONS,
      {
        id: "findings",
        label: "Findings",
        span: "half" as const,
        tab: "live" as const,
        render: () => <p>Findings of this run</p>,
      },
    ];
    renderWithStream(<RunBody runId={RUN_ID} sections={sections} />, {
      state: { run: makeRun() },
    });

    expect(within(panel("live")).getByText("Findings of this run")).toBeInTheDocument();
    expect(screen.getAllByRole("tab")).toHaveLength(3);
  });
});

describe("RunBody wide without tabbed sections", () => {
  it("stacks tiles, scenarios and the event log without tabs", () => {
    stubViewport(true);
    renderWithStream(<RunBody runId={RUN_ID} sections={UNTABBED_SECTIONS} />);

    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.getByRole("region", { name: "Live tiles" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Scenarios" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Event log" })).toBeInTheDocument();
    expect(document.querySelector('[data-slot="run-body"]')).toHaveAttribute(
      "data-layout",
      "stacked",
    );
  });

  it("lets the full width section span both columns and the others share a row", () => {
    stubViewport(true);
    renderWithStream(<RunBody runId={RUN_ID} sections={UNTABBED_SECTIONS} />);

    expect(document.querySelector('[data-section="tiles"]')?.className).toContain("col-span-2");
    expect(document.querySelector('[data-section="scenarios"]')?.className).not.toContain(
      "col-span-2",
    );
    expect(document.querySelector('[data-section="events"]')?.className).not.toContain(
      "col-span-2",
    );
  });
});

describe("RunBody narrow without tabbed sections", () => {
  it("switches to tabs below the breakpoint and keeps every section mounted", async () => {
    stubViewport(false);
    renderWithStream(<RunBody runId={RUN_ID} sections={UNTABBED_SECTIONS} />);

    const tabs = screen.getByRole("tablist", { name: "Run sections" });
    expect(
      within(tabs)
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual(["Tiles", "Scenarios", "Events"]);
    expect(screen.getByRole("tab", { name: "Tiles" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("region", { name: "Event log", hidden: true })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Events" }));

    expect(screen.getByRole("tab", { name: "Events" })).toHaveAttribute("aria-selected", "true");
    expect(document.querySelector('[data-section="events"]')).toHaveAttribute(
      "data-state",
      "active",
    );
    expect(document.querySelector('[data-section="tiles"]')).toHaveAttribute(
      "data-state",
      "inactive",
    );
  });

  it("moves between tabs with the arrow keys", async () => {
    stubViewport(false);
    renderWithStream(<RunBody runId={RUN_ID} sections={UNTABBED_SECTIONS} />);

    screen.getByRole("tab", { name: "Tiles" }).focus();
    await userEvent.keyboard("{ArrowRight}");

    expect(screen.getByRole("tab", { name: "Scenarios" })).toHaveFocus();
  });

  it("follows a viewport change in both directions without losing the sections", () => {
    const viewport = stubViewport(false);
    renderWithStream(<RunBody runId={RUN_ID} sections={UNTABBED_SECTIONS} />);
    expect(screen.getByRole("tablist")).toBeInTheDocument();

    act(() => viewport.resize(true));
    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.getByRole("region", { name: "Scenarios" })).toBeInTheDocument();

    act(() => viewport.resize(false));
    expect(screen.getByRole("tablist")).toBeInTheDocument();
  });

  it("renders an added section as one more tab and one more block", async () => {
    const viewport = stubViewport(false);
    const sections = [
      ...UNTABBED_SECTIONS,
      {
        id: "findings",
        label: "Findings",
        span: "half" as const,
        render: () => <p>Findings of this run</p>,
      },
    ];
    renderWithStream(<RunBody runId={RUN_ID} sections={sections} />);

    await userEvent.click(screen.getByRole("tab", { name: "Findings" }));

    expect(screen.getByText("Findings of this run")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Findings" })).toHaveAttribute("aria-selected", "true");

    act(() => viewport.resize(true));
    expect(document.querySelector('[data-section="findings"]')).toHaveTextContent(
      "Findings of this run",
    );
  });
});

describe("RunBody sections", () => {
  it("defaults to the tiles, scenarios, events and results sections in the documented order", () => {
    expect(RUN_BODY_SECTIONS.map((section) => [section.id, section.tab])).toEqual([
      ["tiles", "live"],
      ["scenarios", "scenarios"],
      ["events", "live"],
      ["results", "results"],
    ]);
    expect(RUN_BODY_TABS_BELOW_PX).toBe(900);
  });

  it("leaves out the sections that do not apply to the kind of the run", () => {
    const sections: readonly RunBodySection[] = [
      { id: "always", label: "Always", span: "half", render: () => <Region name="Always" /> },
      {
        id: "seed-only",
        label: "Seed only",
        span: "half",
        appliesTo: (kind) => kind === "seed",
        render: () => <Region name="Seed only" />,
      },
    ];

    expect(sectionsForKind(sections, "suite").map((section) => section.id)).toEqual(["always"]);
    expect(sectionsForKind(sections, "seed").map((section) => section.id)).toEqual([
      "always",
      "seed-only",
    ]);

    stubViewport(true);
    renderWithStream(<RunBody runId={RUN_ID} sections={sections} />, {
      state: { run: makeRun({ kind: "seed" }) },
    });
    expect(screen.getByRole("region", { name: "Seed only" })).toBeInTheDocument();
  });
});
