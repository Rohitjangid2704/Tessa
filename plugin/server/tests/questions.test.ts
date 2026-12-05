import { HttpResponse, http } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { BASE_URL, IDS, answeredQuestionFixture, errorBody, questionFixture } from "./fixtures";
import { createHarness, mswServer, requestsTo, resetSeen, type Harness } from "./harness";

const API = `${BASE_URL}/api/v1`;
const QUESTIONS_PATH = `/targets/${IDS.target}/questions`;

let harness: Harness;

beforeAll(() => mswServer.listen({ onUnhandledRequest: "error" }));
afterAll(() => mswServer.close());
afterEach(() => mswServer.resetHandlers());

beforeEach(() => {
  resetSeen();
  harness = createHarness();
});

function captureBody() {
  let received: Record<string, unknown> = {};
  mswServer.use(
    http.post(`${API}/targets/:targetId/questions`, async ({ request }) => {
      received = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(questionFixture(0, received), { status: 201 });
    }),
  );
  return () => received;
}

describe("post_question", () => {
  const ask = { feature_id: "feature.1", text: "May a manager see another site?", options: ["Yes", "No"] };

  it("sends the question with free answers allowed by default and returns it", async () => {
    const body = captureBody();
    const result = await harness.call("post_question", { target_id: IDS.target, ...ask });
    expect(result.isError).toBe(false);
    expect(body()).toEqual({ ...ask, allow_free_answer: true });
    expect(result.body.question).toMatchObject({
      feature_id: "feature.1",
      status: "open",
      round: 1,
      options: ["Yes", "No"],
      answer: null,
    });
    expect(requestsTo("POST", QUESTIONS_PATH)).toHaveLength(1);
  });

  it("uses the target selected with get_target and trims the texts", async () => {
    const body = captureBody();
    await harness.call("get_target", { target_id: IDS.target });
    const result = await harness.call("post_question", {
      ...ask,
      text: "  May a manager see another site?  ",
      options: [" Yes ", "No"],
      allow_free_answer: false,
    });
    expect(result.isError).toBe(false);
    expect(body()).toEqual({ ...ask, allow_free_answer: false });
  });

  it("asks for a target when the session has none", async () => {
    const result = await harness.call("post_question", ask);
    expect(result.isError).toBe(true);
    expect(result.body.error.code).toBe("target_required");
    expect(requestsTo("POST", QUESTIONS_PATH)).toHaveLength(0);
  });

  it.each([
    ["one option", { options: ["Only one"] }],
    ["five options", { options: ["a", "b", "c", "d", "e"] }],
    ["options that differ only by case", { options: ["Yes", "yes"] }],
    ["a blank option", { options: ["Yes", "  "] }],
    ["a blank text", { text: "   " }],
    ["a text of 1001 characters", { text: "t".repeat(1001) }],
    ["an option of 201 characters", { options: ["Yes", "o".repeat(201)] }],
    ["an empty feature id", { feature_id: "" }],
  ] as Array<[string, Record<string, unknown>]>)("refuses %s before any request", async (_label, fields) => {
    const result = await harness.call("post_question", { target_id: IDS.target, ...ask, ...fields });
    expect(result.isError).toBe(true);
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("POST", QUESTIONS_PATH)).toHaveLength(0);
  });

  it.each([
    ["question_rounds_exhausted", 409],
    ["question_already_open", 409],
    ["unknown_feature", 422],
  ])("passes the API error %s on", async (code, status) => {
    mswServer.use(
      http.post(`${API}/targets/:targetId/questions`, () =>
        HttpResponse.json(errorBody(code, "Refused"), { status }),
      ),
    );
    const result = await harness.call("post_question", { target_id: IDS.target, ...ask });
    expect(result.isError).toBe(true);
    expect(result.body.error).toMatchObject({ code, status });
  });
});

describe("list_questions", () => {
  it("lists every status by default with the answer summary", async () => {
    const result = await harness.call("list_questions", { target_id: IDS.target });
    expect(result.isError).toBe(false);
    const [request] = requestsTo("GET", QUESTIONS_PATH);
    expect(request?.search).toBe("?limit=50");
    expect(result.body.has_more).toBe(false);
    expect(result.body.questions).toHaveLength(2);
    expect(result.body.questions[0]).toMatchObject({ status: "open", round: 1, answer: null });
    expect(result.body.questions[1]).toMatchObject({
      status: "answered",
      options: ["Yes", "No"],
      answer: {
        choice: "No",
        text: "Only the own site",
        answered_by_name: "Pat Reviewer",
        answered_at: "2026-10-08T11:00:00Z",
      },
    });
  });

  it("sends the status filter as repeated parameters, the feature and the limit", async () => {
    await harness.call("list_questions", {
      target_id: IDS.target,
      status: ["answered", "open"],
      feature_id: "feature.1",
      limit: 20,
    });
    const [request] = requestsTo("GET", QUESTIONS_PATH);
    const query = new URLSearchParams(request?.search);
    expect(query.getAll("status")).toEqual(["answered", "open"]);
    expect(query.get("feature_id")).toBe("feature.1");
    expect(query.get("limit")).toBe("20");
  });

  it("takes one status as a plain value and follows the selected target", async () => {
    await harness.call("get_target", { target_id: IDS.target });
    await harness.call("list_questions", { status: "answered" });
    const [request] = requestsTo("GET", QUESTIONS_PATH);
    expect(new URLSearchParams(request?.search).getAll("status")).toEqual(["answered"]);
  });

  it("says there are more when the API has another page", async () => {
    mswServer.use(
      http.get(`${API}/targets/:targetId/questions`, () =>
        HttpResponse.json({ items: [answeredQuestionFixture(0)], next_cursor: "next", total: null }),
      ),
    );
    const result = await harness.call("list_questions", { target_id: IDS.target });
    expect(result.body.has_more).toBe(true);
  });

  it("keeps the answers readable and carries no field named key", async () => {
    const result = await harness.call("list_questions", { target_id: IDS.target });
    expect(result.text).toContain("Only the own site");
    expect(result.text).not.toContain("[redacted]");
    expect(result.text).not.toContain('"key"');
  });

  it("cuts the list to the size budget and says so", async () => {
    const long = "w".repeat(900);
    const items = Array.from({ length: 200 }, (_, index) =>
      answeredQuestionFixture(index, {
        text: long,
        answer: {
          choice: "No",
          text: "a".repeat(2000),
          answered_by: IDS.user,
          answered_by_name: "Pat Reviewer",
          answered_at: "2026-10-08T11:00:00Z",
        },
      }),
    );
    mswServer.use(
      http.get(`${API}/targets/:targetId/questions`, () =>
        HttpResponse.json({ items, next_cursor: null, total: null }),
      ),
    );
    const result = await harness.call("list_questions", { target_id: IDS.target, limit: 200 });
    expect(result.body.truncated).toBe(true);
    expect(result.body.has_more).toBe(true);
    expect(result.body.questions.length).toBeGreaterThan(0);
    expect(result.body.questions.length).toBeLessThan(200);
  });

  it("asks for a target when the session has none", async () => {
    const result = await harness.call("list_questions", {});
    expect(result.body.error.code).toBe("target_required");
  });
});
