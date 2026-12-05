import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MEMBER_USER } from "@/mocks/factories/users";
import {
  liveSessionId,
  resetLiveSessionsMock,
  type LiveSessionKey,
} from "@/mocks/handlers/live-sessions";
import { STAGE_ONE_IDS } from "@/mocks/stage1/seed";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen, userEvent, waitFor, within } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { describeCount, SessionsView } from "./sessions-view";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const TARGET_ID = STAGE_ONE_IDS.gracie;
const OPEN_GOAL = "Look for pages a viewer can open but should not";
const CHAT_GOAL = "Check that the assistant refuses to book a room for a past date";
const NOT_CONFIRMED_GOAL = "Look for a server error on the guest request form";
const CONFIRMED_GOAL = "Check that a manager cannot read the occupancy report of another site";

beforeEach(async () => {
  resetLiveSessionsMock();
  resetLocation(`/targets/${TARGET_ID}/sessions`);
  await signInAs(MEMBER_USER);
});

describe("SessionsView", () => {
  it("lists the sessions of the target, newest first", async () => {
    renderWithProviders(<SessionsView targetId={TARGET_ID} />);

    const list = await screen.findByRole("list", { name: "Live sessions" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((row) => row.getAttribute("data-session-id"))).toEqual([
      liveSessionId(TARGET_ID, "open"),
      liveSessionId(TARGET_ID, "chat_no_claim"),
      liveSessionId(TARGET_ID, "not_confirmed"),
      liveSessionId(TARGET_ID, "confirmed"),
    ]);
    expect(screen.getByText("4 sessions")).toBeInTheDocument();
  });

  it("shows the goal, kind, role, status and actions of a session", async () => {
    renderWithProviders(<SessionsView targetId={TARGET_ID} />);

    await screen.findByText(OPEN_GOAL);
    const row = document.querySelector(`[data-session-id="${liveSessionId(TARGET_ID, "open")}"]`);
    expect(row).not.toBeNull();
    const open = within(row as HTMLElement);
    expect(open.getByText("Open")).toBeInTheDocument();
    expect(open.getByText("Browser")).toBeInTheDocument();
    expect(open.getByText("viewer")).toBeInTheDocument();
    expect(open.getByText(/3 of 40 actions/)).toBeInTheDocument();
  });

  it("says for each session whether replay confirmed its claim", async () => {
    renderWithProviders(<SessionsView targetId={TARGET_ID} />);

    await screen.findByText(CONFIRMED_GOAL);
    function chipOf(key: LiveSessionKey): string | null | undefined {
      const row = document.querySelector(`[data-session-id="${liveSessionId(TARGET_ID, key)}"]`);
      return row?.querySelector("[data-claim-status]")?.textContent;
    }
    expect(chipOf("confirmed")).toBe("Confirmed by replay");
    expect(chipOf("not_confirmed")).toBe("Not confirmed");
    expect(chipOf("chat_no_claim")).toBe("No claim");
    expect(chipOf("open")).toBe("No claim");
  });

  it("links each session to its detail page", async () => {
    renderWithProviders(<SessionsView targetId={TARGET_ID} />);

    expect(await screen.findByRole("link", { name: CONFIRMED_GOAL })).toHaveAttribute(
      "href",
      `/targets/${TARGET_ID}/sessions/${liveSessionId(TARGET_ID, "confirmed")}`,
    );
  });

  it("filters the list to open and to finished sessions", async () => {
    const user = userEvent.setup();
    renderWithProviders(<SessionsView targetId={TARGET_ID} />);
    await screen.findByText(OPEN_GOAL);

    await user.click(screen.getByRole("button", { name: "Open" }));
    await waitFor(() => expect(screen.queryByText(CHAT_GOAL)).not.toBeInTheDocument());
    expect(screen.getByText(OPEN_GOAL)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open" })).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByRole("button", { name: "Finished" }));
    expect(await screen.findByText(CHAT_GOAL)).toBeInTheDocument();
    expect(screen.getByText(NOT_CONFIRMED_GOAL)).toBeInTheDocument();
    expect(screen.getByText(CONFIRMED_GOAL)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(OPEN_GOAL)).not.toBeInTheDocument());
  });

  it("says that there is no session yet", async () => {
    server.use(
      http.get("*/api/v1/live-sessions", () =>
        HttpResponse.json({ items: [], next_cursor: null, total: 0 }),
      ),
    );
    renderWithProviders(<SessionsView targetId={TARGET_ID} />);

    expect(
      await screen.findByRole("heading", { name: "No live sessions yet" }),
    ).toBeInTheDocument();
  });
});

describe("describeCount", () => {
  it("counts the sessions and says when the page is only the first part", () => {
    expect(describeCount(1, 1)).toBe("1 session");
    expect(describeCount(3, null)).toBe("3 sessions");
    expect(describeCount(3, 7)).toBe("3 sessions, the first 3 of 7");
  });
});
