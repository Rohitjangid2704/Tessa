import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { resetDemoMock } from "@/mocks/handlers/demo";
import { MEMBER_USER } from "@/mocks/factories/users";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen, userEvent, waitFor } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { DemoCard } from "./demo-card";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const NO_TARGETS = { items: [], next_cursor: null, total: 0 };

beforeEach(async () => {
  resetDemoMock({ available: true });
  resetLocation("/");
  await signInAs(MEMBER_USER);
  server.use(http.get("*/api/v1/targets", () => HttpResponse.json(NO_TARGETS)));
});

describe("DemoCard", () => {
  it("offers the demo on an empty home page and ends on the finding", async () => {
    const user = userEvent.setup();
    renderWithProviders(<DemoCard />);

    await user.click(await screen.findByRole("button", { name: "Try the demo" }));

    const link = await screen.findByRole("link", { name: "Open the finding" }, { timeout: 30_000 });
    expect(link).toHaveAttribute("href", expect.stringMatching(/^\/findings\//));
    expect(screen.getByRole("link", { name: "Open the run" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Demo progress" }).children).toHaveLength(9);
  }, 40_000);

  it("stays out of the way once the workspace has a target", async () => {
    server.use(
      http.get("*/api/v1/targets", () =>
        HttpResponse.json({ ...NO_TARGETS, items: [{ id: "t1", name: "Gracie" }], total: 1 }),
      ),
    );
    renderWithProviders(<DemoCard />);

    await waitFor(() => expect(document.querySelector("[data-slot=demo-card]")).toBeNull());
    expect(screen.queryByRole("button", { name: "Try the demo" })).toBeNull();
  });

  it("is not shown when this Tessa has no demo app", async () => {
    resetDemoMock({ available: false });
    renderWithProviders(<DemoCard />);

    await waitFor(() => expect(document.querySelector("[data-slot=demo-card]")).toBeNull());
  });

  it("says why the demo stopped and offers to try again", async () => {
    server.use(
      http.get("*/api/v1/demo", () =>
        HttpResponse.json({
          available: true,
          state: "failed",
          steps: [
            { key: "target", title: "Create the demo target", status: "failed", detail: "boom" },
          ],
          target_id: null,
          run_id: null,
          finding_id: null,
          error: "the demo app does not answer",
        }),
      ),
    );
    renderWithProviders(<DemoCard />);

    expect(await screen.findByRole("alert")).toHaveTextContent("the demo app does not answer");
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled();
  });
});
