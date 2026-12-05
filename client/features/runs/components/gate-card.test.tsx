import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { qk } from "@/lib/api/query-keys";
import { buildGateDecision } from "@/mocks/handlers/gate";
import { MEMBER_USER } from "@/mocks/factories/users";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen, within } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { GateCard } from "./gate-card";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const RUN_ID = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b8e11";

const PASSING = {
  ...buildGateDecision(RUN_ID),
  status: "pass" as const,
  exit_code: 0,
  blocked: [],
  advisory: [],
  waived: [],
  shadowed: [],
  summary: "The gate passes.",
};

beforeEach(async () => {
  resetLocation("/");
  await signInAs(MEMBER_USER);
  server.use(
    http.get("*/api/v1/runs/:run_id/gate", () => HttpResponse.json(buildGateDecision(RUN_ID))),
  );
});

describe("GateCard", () => {
  it("shows the status, the summary and every list of the decision", async () => {
    renderWithProviders(<GateCard runId={RUN_ID} finished />);

    expect(await screen.findByText("Release gate")).toBeInTheDocument();
    expect(screen.getByText("Fail")).toBeInTheDocument();
    expect(screen.getByText(/The gate fails with 1 blocking item/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Blocked \(1\)/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Advisory \(1\)/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Waived \(1\)/ })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /In shadow \(1\)/ })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /Uncertain/ })).not.toBeInTheDocument();
  });

  it("gives every item its reason and links it to its finding", async () => {
    renderWithProviders(<GateCard runId={RUN_ID} finished />);

    const blocked = await screen.findByRole("region", { name: /Blocked/ });
    expect(
      within(blocked).getByText("a wrong result finding at high severity blocks under the policy"),
    ).toBeInTheDocument();
    const link = within(blocked).getByRole("link", { name: "Open issue count is wrong" });
    expect(link).toHaveAttribute(
      "href",
      expect.stringContaining("/findings/0198f6f2-5c01-7a10-8c11-2d3e4f5a6b01"),
    );
  });

  it("says who waived a known gap and until when", async () => {
    renderWithProviders(<GateCard runId={RUN_ID} finished />);

    const waived = await screen.findByRole("region", { name: /Waived/ });
    const note = within(waived).getByText(/Waived until/);
    expect(note).toHaveTextContent("by Asha Rao.");
    expect(note.querySelector("time")).toHaveAttribute("datetime", "2026-12-01T00:00:00.000Z");
  });

  it("leaves out the lists that are empty", async () => {
    server.use(http.get("*/api/v1/runs/:run_id/gate", () => HttpResponse.json(PASSING)));
    renderWithProviders(<GateCard runId={RUN_ID} finished />);

    expect(await screen.findByText("The gate passes.")).toBeInTheDocument();
    expect(screen.getByText("Pass")).toBeInTheDocument();
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });

  it("asks nothing and shows nothing until the run has finished", () => {
    let asked = false;
    server.use(
      http.get("*/api/v1/runs/:run_id/gate", () => {
        asked = true;
        return HttpResponse.json(buildGateDecision(RUN_ID));
      }),
    );

    renderWithProviders(<GateCard runId={RUN_ID} finished={false} />);

    expect(screen.queryByText("Release gate")).not.toBeInTheDocument();
    expect(asked).toBe(false);
  });

  it("shows nothing when the decision cannot be loaded", async () => {
    server.use(http.get("*/api/v1/runs/:run_id/gate", () => HttpResponse.error()));

    const { queryClient } = renderWithProviders(<GateCard runId={RUN_ID} finished />);

    await vi.waitFor(() =>
      expect(queryClient.getQueryState(qk.runs.gate(RUN_ID))?.status).toBe("error"),
    );
    expect(screen.queryByText("Release gate")).not.toBeInTheDocument();
  });
});
