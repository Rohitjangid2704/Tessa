import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MEMBER_USER } from "@/mocks/factories/users";
import {
  liveSessionId,
  resetLiveSessionsMock,
  seedLiveSessions,
  type LiveSessionKey,
} from "@/mocks/handlers/live-sessions";
import { STAGE_ONE_IDS } from "@/mocks/stage1/seed";
import type { LiveSession } from "@/lib/api/types";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen, within } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { SessionDetail } from "./session-detail";
import { describeTimeLeft } from "./session-parts";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const TARGET_ID = STAGE_ONE_IDS.gracie;

function sessionOf(key: LiveSessionKey): LiveSession {
  const id = liveSessionId(TARGET_ID, key);
  const found = seedLiveSessions(TARGET_ID).find((item) => item.id === id);
  if (found === undefined) {
    throw new Error(`the mock has no ${key} session`);
  }
  return found;
}

function renderDetail(key: LiveSessionKey, targetId: string = TARGET_ID) {
  return renderWithProviders(
    <SessionDetail targetId={targetId} sessionId={liveSessionId(TARGET_ID, key)} />,
  );
}

beforeEach(async () => {
  resetLiveSessionsMock();
  resetLocation(`/targets/${TARGET_ID}/sessions`);
  await signInAs(MEMBER_USER);
});

describe("SessionDetail claim", () => {
  it("links the finding and the saved scenario when replay confirmed the claim", async () => {
    const session = sessionOf("confirmed");
    renderDetail("confirmed");

    const claim = await screen.findByRole("region", { name: "Claim and replay" });
    expect(claim).toHaveAttribute("data-claim-status", "confirmed");
    expect(within(claim).getByText(session.claim ?? "")).toBeInTheDocument();
    expect(within(claim).getByText(/Replay confirmed this claim/)).toBeInTheDocument();
    expect(within(claim).getByRole("link", { name: /^finding / })).toHaveAttribute(
      "href",
      `/findings/${session.finding_id}`,
    );
    expect(within(claim).getByRole("link", { name: "Open the saved scenario" })).toHaveAttribute(
      "href",
      `/scenarios/${session.scenario_id}`,
    );
  });

  it("says that no finding was filed when replay did not confirm the claim", async () => {
    const session = sessionOf("not_confirmed");
    renderDetail("not_confirmed");

    const claim = await screen.findByRole("region", { name: "Claim and replay" });
    expect(claim).toHaveAttribute("data-claim-status", "not_confirmed");
    expect(within(claim).getByText(session.claim ?? "")).toBeInTheDocument();
    expect(
      within(claim).getByText("Replay did not confirm this claim; no finding was filed."),
    ).toBeInTheDocument();
    expect(within(claim).queryByRole("link")).not.toBeInTheDocument();
  });

  it("says that nothing was found when a finished session made no claim", async () => {
    renderDetail("chat_no_claim");

    const claim = await screen.findByRole("region", { name: "Claim and replay" });
    expect(claim).toHaveAttribute("data-claim-status", "none");
    expect(within(claim).getByText("No claim made: nothing found.")).toBeInTheDocument();
    expect(within(claim).queryByRole("link")).not.toBeInTheDocument();
  });
});

describe("SessionDetail header and steps", () => {
  it("shows the goal, role, status, caps, cost and time left of an open session", async () => {
    renderDetail("open");

    expect(
      await screen.findByRole("heading", { level: 2, name: sessionOf("open").goal }),
    ).toBeInTheDocument();
    expect(screen.getByText("Open")).toBeInTheDocument();
    expect(screen.getByText("viewer")).toBeInTheDocument();
    expect(screen.getByText("3 of 40")).toBeInTheDocument();
    expect(screen.getByText("15 min")).toBeInTheDocument();
    expect(screen.getByText("$0.0412 of $1.00")).toBeInTheDocument();
    expect(screen.getByText("Time left")).toBeInTheDocument();
    expect(screen.getByText(/^(9|10) min \d+ s$/)).toBeInTheDocument();
    expect(screen.getByText("No claim yet. The session is still open.")).toBeInTheDocument();
  });

  it("lists the steps in order with a mark for each result", async () => {
    renderDetail("not_confirmed");

    const steps = await screen.findByRole("list", { name: "Steps" });
    const rows = within(steps).getAllByRole("listitem");
    expect(rows).toHaveLength(4);
    const first = within(rows[0] as HTMLElement);
    expect(first.getByText("Opened the page New request")).toBeInTheDocument();
    expect(first.getByText("1")).toBeInTheDocument();
    expect(first.getByText("Succeeded")).toBeInTheDocument();
    const last = within(rows[3] as HTMLElement);
    expect(last.getByText("The form showed a server error")).toBeInTheDocument();
    expect(last.getByText("4")).toBeInTheDocument();
    expect(last.getByText("Failed")).toBeInTheDocument();
    expect(last.getByText("https://gracie.example.test/requests/new")).toBeInTheDocument();
  });

  it("marks the steps of a chat session as turns", async () => {
    renderDetail("chat_no_claim");

    const steps = await screen.findByRole("list", { name: "Steps" });
    expect(within(steps).getAllByText(/^Turn,/)).toHaveLength(2);
    expect(screen.getByText("Chat")).toBeInTheDocument();
  });

  it("has no controls: the agent acts through the plugin", async () => {
    renderDetail("open");

    await screen.findByRole("list", { name: "Steps" });
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("polls while the session is open", async () => {
    let requests = 0;
    server.use(
      http.get("*/api/v1/live-sessions/:id", () => {
        requests += 1;
        return HttpResponse.json(sessionOf("open"));
      }),
    );
    renderDetail("open");
    await screen.findByRole("list", { name: "Steps" });
    const afterFirstLoad = requests;

    await vi.waitFor(() => expect(requests).toBeGreaterThan(afterFirstLoad), { timeout: 6_000 });
  }, 10_000);
});

describe("SessionDetail errors", () => {
  it("says not found for a session of another target", async () => {
    renderDetail("confirmed", STAGE_ONE_IDS.billing);

    expect(await screen.findByRole("heading", { name: "Session not found" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to sessions" })).toHaveAttribute(
      "href",
      `/targets/${STAGE_ONE_IDS.billing}/sessions`,
    );
  });

  it("says not found for an unknown session", async () => {
    renderWithProviders(
      <SessionDetail targetId={TARGET_ID} sessionId="0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9999" />,
    );

    expect(await screen.findByRole("heading", { name: "Session not found" })).toBeInTheDocument();
  });
});

describe("describeTimeLeft", () => {
  const NOW = Date.parse("2026-11-17T10:00:00.000Z");

  it("shows the time until the deadline", () => {
    expect(describeTimeLeft("2026-11-17T10:12:30.000Z", NOW)).toBe("12 min 30 s");
    expect(describeTimeLeft("2026-11-17T10:00:45.000Z", NOW)).toBe("45 s");
  });

  it("says when the deadline has passed", () => {
    expect(describeTimeLeft("2026-11-17T10:00:00.000Z", NOW)).toBe("Deadline passed");
    expect(describeTimeLeft("2026-11-17T09:00:00.000Z", NOW)).toBe("Deadline passed");
  });

  it("gives n/a for a deadline that is not a date", () => {
    expect(describeTimeLeft("soon", NOW)).toBe("n/a");
  });
});
