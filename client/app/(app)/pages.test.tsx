import type { Metadata } from "next";
import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MEMBER_USER } from "@/mocks/factories/users";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen } from "@/tests/utils/render";
import FindingsPage, { metadata as findingsMetadata } from "./findings/page";
import HomePage, { metadata as homeMetadata } from "./page";
import RunsPage, { metadata as runsMetadata } from "./runs/page";
import ScenariosPage, { metadata as scenariosMetadata } from "./scenarios/page";
import SeedsPage, { metadata as seedsMetadata } from "./seeds/page";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => ({
  ...(await import("@/tests/utils/fake-navigation")),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/lib/sse/use-event-stream", async () => {
  const { createInitialEventStreamState } = await import("@/lib/sse/stream");
  const idle = createInitialEventStreamState();
  return { useEventStream: () => idle };
});

type PageCase = {
  name: string;
  Page: () => ReactElement;
  metadata: Metadata;
  loaded: () => Promise<unknown>;
};

type TitledPageCase = PageCase & { heading: string };

const home: TitledPageCase = {
  name: "Home",
  Page: HomePage,
  metadata: homeMetadata,
  heading: "Home",
  loaded: () => screen.findByRole("table", { name: "Last runs" }),
};

const runs: TitledPageCase = {
  name: "Runs",
  Page: RunsPage,
  metadata: runsMetadata,
  heading: "Runs",
  loaded: () => screen.findByText(/^Showing \d+ of \d+ runs$/),
};

const findings: TitledPageCase = {
  name: "Findings",
  Page: FindingsPage,
  metadata: findingsMetadata,
  heading: "Findings",
  loaded: () => screen.findByRole("heading", { level: 2, name: /^New/ }),
};

const seeds: TitledPageCase = {
  name: "Seeds",
  Page: SeedsPage,
  metadata: seedsMetadata,
  heading: "Seeds",
  loaded: () => screen.findByText(/^Showing \d+ of \d+ versions$/),
};

const scenarios: PageCase = {
  name: "Scenarios",
  Page: ScenariosPage,
  metadata: scenariosMetadata,
  loaded: () => screen.findByText(/^Showing \d+ of \d+ scenarios$/),
};

const titledPages = [home, runs, findings, seeds];
const pages = [home, scenarios, runs, findings, seeds];

beforeEach(async () => {
  window.localStorage.clear();
  resetLocation("/");
  await signInAs(MEMBER_USER);
});

describe("app pages", () => {
  it.each(pages)("$name is titled after its screen in the browser", ({ name, metadata }) => {
    expect(metadata.title).toBe(name);
  });

  it.each(titledPages)(
    "$name shows its heading and then its data from the API",
    async ({ Page, heading, loaded }) => {
      renderWithProviders(<Page />);

      expect(screen.getByRole("heading", { level: 1, name: heading })).toBeInTheDocument();
      await loaded();
    },
  );

  it("shows the scenario filters above the scenario list, and leaves its heading to the layout", async () => {
    renderWithProviders(<ScenariosPage />);

    expect(await screen.findByRole("search", { name: "Filter scenarios" })).toBeInTheDocument();
    await scenarios.loaded();
    expect(screen.getByRole("table", { name: "Scenarios" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1 })).not.toBeInTheDocument();
  });

  it.each(pages)(
    "$name never renders its own main landmark because the shell owns it",
    async ({ Page, loaded }) => {
      const { container } = renderWithProviders(<Page />);

      await loaded();
      expect(container.querySelector("main")).toBeNull();
    },
  );
});
