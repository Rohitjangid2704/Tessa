import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MEMBER_USER } from "@/mocks/factories/users";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { SetupChecklist } from "./setup-checklist";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const TARGET_ID = "00000000-0000-4000-8000-000000000001";

function checklist(done: boolean[], inFlight = 0) {
  const titles = [
    ["bundle", "A bundle is uploaded"],
    ["environment", "The environment is complete"],
    ["health", "The health checks are green"],
    ["run", "The first run is done"],
  ] as const;
  return {
    target_id: TARGET_ID,
    complete: done.every(Boolean),
    items: titles.map(([id, title], index) => ({
      id,
      title,
      done: done[index] ?? false,
      detail: `detail of ${id}`,
      next_step: done[index] ? null : `do ${id}`,
    })),
    in_flight: [
      {
        id: "findings_in_fix",
        title: "Findings in fix or verifying",
        count: inFlight,
        next_step: inFlight > 0 ? "check the fix" : null,
      },
    ],
  };
}

beforeEach(async () => {
  resetLocation("/");
  await signInAs(MEMBER_USER);
});

describe("SetupChecklist", () => {
  it("lists the four steps and says what to do next for the ones not done", async () => {
    server.use(
      http.get("*/api/v1/targets/:id/setup", () =>
        HttpResponse.json(checklist([true, false, false, false])),
      ),
    );
    renderWithProviders(<SetupChecklist targetId={TARGET_ID} />);

    const steps = await screen.findByRole("list", { name: "Setup steps" });
    expect(steps.children).toHaveLength(4);
    expect(screen.getByText("do environment")).toBeInTheDocument();
    expect(screen.queryByText("do bundle")).toBeNull();
  });

  it("shows only the work in flight once the setup is complete", async () => {
    server.use(
      http.get("*/api/v1/targets/:id/setup", () =>
        HttpResponse.json(checklist([true, true, true, true], 2)),
      ),
    );
    renderWithProviders(<SetupChecklist targetId={TARGET_ID} />);

    expect(await screen.findByText("Work in flight")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Work in flight" })).toHaveTextContent(
      "Findings in fix or verifying: 2",
    );
  });

  it("disappears when everything is done and nothing is open", async () => {
    server.use(
      http.get("*/api/v1/targets/:id/setup", () =>
        HttpResponse.json(checklist([true, true, true, true])),
      ),
    );
    renderWithProviders(<SetupChecklist targetId={TARGET_ID} />);

    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(document.querySelector("[data-slot=setup-checklist]")).toBeNull();
  });
});
