import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Question } from "@/lib/api/types";
import { MEMBER_USER } from "@/mocks/factories/users";
import { resetQuestionsMock } from "@/mocks/handlers/questions";
import { signInAs } from "@/tests/utils/api-session";
import { renderWithProviders, screen, userEvent } from "@/tests/utils/render";
import { AnswerForm, OTHER_ANSWER, buildAnswer, takesFreeText } from "./answer-form";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_API_URL = "http://localhost:8000";
});

function makeQuestion(overrides: Partial<Question> = {}): Question {
  return {
    id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9301",
    target_id: "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b9001",
    bundle_id: null,
    bundle_version: null,
    feature_id: "reports.read.occupancy_summary",
    text: "May a manager read another site?",
    options: ["No", "Yes"],
    allow_free_answer: true,
    status: "open",
    round: 1,
    asked_by: null,
    asked_by_name: null,
    created_at: "2026-10-02T09:15:00.000Z",
    answer: null,
    ...overrides,
  };
}

beforeEach(async () => {
  resetQuestionsMock();
  await signInAs(MEMBER_USER);
});

describe("buildAnswer", () => {
  it("sends the chosen option", () => {
    expect(buildAnswer(makeQuestion(), "1", "ignored")).toEqual({ choice: "Yes" });
  });

  it("sends the written answer once something else is chosen", () => {
    expect(buildAnswer(makeQuestion(), OTHER_ANSWER, "  Only on Mondays  ")).toEqual({
      text: "Only on Mondays",
    });
  });

  it("has no answer yet when nothing is chosen or the text is blank", () => {
    expect(buildAnswer(makeQuestion(), null, "text")).toBeNull();
    expect(buildAnswer(makeQuestion(), OTHER_ANSWER, "   ")).toBeNull();
  });

  it("takes only the written answer when there are no options", () => {
    const question = makeQuestion({ options: [] });
    expect(takesFreeText(question, null)).toBe(true);
    expect(buildAnswer(question, null, "Free text")).toEqual({ text: "Free text" });
  });

  it("refuses a written answer when the question does not allow one", () => {
    const question = makeQuestion({ allow_free_answer: false });
    expect(takesFreeText(question, OTHER_ANSWER)).toBe(false);
    expect(buildAnswer(question, OTHER_ANSWER, "Free text")).toBeNull();
  });
});

describe("AnswerForm", () => {
  it("offers the options and keeps Send answer off until one is chosen", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AnswerForm question={makeQuestion()} />);

    expect(screen.getByRole("radio", { name: "No" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Yes" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Something else" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Your answer")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send answer" })).toBeDisabled();

    await user.click(screen.getByRole("radio", { name: "Yes" }));
    expect(screen.getByRole("button", { name: "Send answer" })).toBeEnabled();
  });

  it("shows the text field only for something else", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AnswerForm question={makeQuestion()} />);

    await user.click(screen.getByRole("radio", { name: "Something else" }));
    expect(screen.getByLabelText("Your answer")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send answer" })).toBeDisabled();

    await user.type(screen.getByLabelText("Your answer"), "Only the manager of the site");
    expect(screen.getByRole("button", { name: "Send answer" })).toBeEnabled();
  });

  it("has no something else option when free answers are not allowed", () => {
    renderWithProviders(<AnswerForm question={makeQuestion({ allow_free_answer: false })} />);

    expect(screen.queryByRole("radio", { name: "Something else" })).not.toBeInTheDocument();
  });

  it("shows the text field alone when the question has no options", () => {
    renderWithProviders(<AnswerForm question={makeQuestion({ options: [] })} />);

    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Your answer")).toBeInTheDocument();
  });

  it("always offers to withdraw the question", () => {
    renderWithProviders(<AnswerForm question={makeQuestion()} />);

    expect(screen.getByRole("button", { name: "Withdraw question" })).toBeEnabled();
  });
});
