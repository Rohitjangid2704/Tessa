import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MEMBER_USER, VIEWER_USER } from "@/mocks/factories/users";
import { resetQuestionsMock } from "@/mocks/handlers/questions";
import { signInAs } from "@/tests/utils/api-session";
import { resetLocation } from "@/tests/utils/fake-navigation";
import { renderWithProviders, screen, userEvent, waitFor, within } from "@/tests/utils/render";
import { server } from "@/tests/utils/server";
import { describeCount, QuestionsView } from "./questions-view";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

vi.mock("next/navigation", async () => await import("@/tests/utils/fake-navigation"));

const TARGET_ID = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9001";
const OPEN_TEXT = "May a manager read the occupancy of a site other than their own?";
const ANSWERED_TEXT = "Is an empty request list a normal state or an error?";

beforeEach(async () => {
  resetQuestionsMock();
  resetLocation(`/targets/${TARGET_ID}/questions`);
  await signInAs(MEMBER_USER);
});

describe("QuestionsView", () => {
  it("lists every question with its feature, round and asker", async () => {
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);

    expect(await screen.findByText(OPEN_TEXT)).toBeInTheDocument();
    expect(screen.getByText(ANSWERED_TEXT)).toBeInTheDocument();
    expect(screen.getByText("reports.read.occupancy_summary")).toBeInTheDocument();
    expect(screen.getAllByText("Round 1")).toHaveLength(2);
    expect(screen.getAllByText(/Asked by Member/)).toHaveLength(2);
    expect(screen.getByText("2 questions")).toBeInTheDocument();
  });

  it("shows who answered an answered question and when", async () => {
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);

    await screen.findByText(ANSWERED_TEXT);
    const card = document.querySelector('[data-status="answered"]');
    expect(card).not.toBeNull();
    expect(within(card as HTMLElement).getByText("A normal state")).toBeInTheDocument();
    expect(within(card as HTMLElement).getByText(/Answered by Admin on/)).toBeInTheDocument();
    expect(
      within(card as HTMLElement).queryByRole("button", { name: "Send answer" }),
    ).not.toBeInTheDocument();
  });

  it("filters the list to open and to answered questions", async () => {
    const user = userEvent.setup();
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);
    await screen.findByText(OPEN_TEXT);

    await user.click(screen.getByRole("button", { name: "Open" }));
    await waitFor(() => expect(screen.queryByText(ANSWERED_TEXT)).not.toBeInTheDocument());
    expect(screen.getByText(OPEN_TEXT)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Open" })).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByRole("button", { name: "Answered" }));
    expect(await screen.findByText(ANSWERED_TEXT)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(OPEN_TEXT)).not.toBeInTheDocument());
  });

  it("lets a member answer an open question and then shows the answer", async () => {
    const user = userEvent.setup();
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);

    await user.click(await screen.findByRole("radio", { name: "Yes, every site" }));
    await user.click(screen.getByRole("button", { name: "Send answer" }));

    expect(await screen.findByText(/Answered by Member on/)).toBeInTheDocument();
    expect(screen.getByText("Yes, every site")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send answer" })).not.toBeInTheDocument();
  });

  it("sends a written answer when the member picks something else", async () => {
    const user = userEvent.setup();
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);

    await user.click(await screen.findByRole("radio", { name: "Something else" }));
    await user.type(screen.getByLabelText("Your answer"), "Only the manager of the site");
    await user.click(screen.getByRole("button", { name: "Send answer" }));

    expect(await screen.findByText("Only the manager of the site")).toBeInTheDocument();
    expect(await screen.findByText(/Answered by Member on/)).toBeInTheDocument();
  });

  it("lets a member withdraw an open question", async () => {
    const user = userEvent.setup();
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);

    await user.click(await screen.findByRole("button", { name: "Withdraw question" }));

    expect(await screen.findByText("Withdrawn")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Withdraw question" })).not.toBeInTheDocument();
  });

  it("is read-only for a viewer", async () => {
    await signInAs(VIEWER_USER);
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);

    expect(
      await screen.findByText("Viewers can read the questions but cannot answer them."),
    ).toBeInTheDocument();
    expect(await screen.findByText(OPEN_TEXT)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Send answer" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Withdraw question" })).not.toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  });

  it("says that nothing was asked yet", async () => {
    server.use(
      http.get("*/api/v1/targets/:target_id/questions", () =>
        HttpResponse.json({ items: [], next_cursor: null, total: 0 }),
      ),
    );
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);

    expect(await screen.findByRole("heading", { name: "No questions yet" })).toBeInTheDocument();
  });

  it("shows the failure of a bad answer on the form", async () => {
    const user = userEvent.setup();
    server.use(
      http.put("*/api/v1/questions/:question_id/answer", () =>
        HttpResponse.json(
          {
            error: {
              code: "conflict",
              message: "The question is withdrawn, not open",
              request_id: "req-7",
              details: [],
            },
          },
          { status: 409 },
        ),
      ),
    );
    renderWithProviders(<QuestionsView targetId={TARGET_ID} />);

    await user.click(await screen.findByRole("radio", { name: "Yes, every site" }));
    await user.click(screen.getByRole("button", { name: "Send answer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The question is withdrawn");
  });
});

describe("describeCount", () => {
  it("counts the questions and says when the page is only the first part", () => {
    expect(describeCount(1, 1)).toBe("1 question");
    expect(describeCount(3, null)).toBe("3 questions");
    expect(describeCount(3, 7)).toBe("3 questions, the first 3 of 7");
  });
});
