import { HttpResponse, http } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { TOOLS } from "../src/tools";
import { OBSERVATION_MAX_CHARS } from "../src/tools/live";
import {
  BASE_URL,
  IDS,
  TOKEN,
  errorBody,
  liveActionResult,
  liveCheckResult,
  liveSession,
  liveStep,
  liveTurnResult,
  target,
} from "./fixtures";
import {
  LIVE_OPEN_ARGS,
  SESSION_TOOLS,
  createHarness,
  mswServer,
  requestsTo,
  resetSeen,
  type Harness,
} from "./harness";

const API = `${BASE_URL}/api/v1`;
const SESSION = `/live-sessions/${IDS.liveSession}`;

let harness: Harness;

beforeAll(() => mswServer.listen({ onUnhandledRequest: "error" }));
afterAll(() => mswServer.close());
afterEach(() => mswServer.resetHandlers());

beforeEach(() => {
  resetSeen();
  harness = createHarness();
});

async function open(overrides: Record<string, unknown> = {}) {
  const result = await harness.call("open_live_session", { ...LIVE_OPEN_ARGS, ...overrides });
  expect(result.isError, result.text).toBe(false);
  return result;
}

function captureBody(path: string, answer: () => Response) {
  let received: Record<string, unknown> | undefined;
  mswServer.use(
    http.post(`${API}${path}`, async ({ request }) => {
      received = (await request.json()) as Record<string, unknown>;
      return answer();
    }),
  );
  return () => received;
}

function answerAction(fields: Record<string, unknown>) {
  mswServer.use(
    http.post(`${API}/live-sessions/:id/actions`, () => HttpResponse.json(liveActionResult(fields))),
  );
}

describe("open_live_session", () => {
  it("is the one write tool of the session and says what the approval covers", () => {
    const byName = (name: string) => TOOLS.find((tool) => tool.name === name);
    expect(byName("open_live_session")?.access).toBe("write");
    for (const name of SESSION_TOOLS) {
      expect(byName(name)?.access, name).toBe("session");
      expect(byName(name)?.description, name).toMatch(/^Write, covered by the approval of open_live_session/);
    }
    const description = byName("open_live_session")?.description ?? "";
    expect(description).toMatch(/asks the user/);
    expect(description).toMatch(/shows the target, the role, the goal and the three caps/);
    for (const required of ["max_actions", "max_minutes", "max_cost_usd", "role", "goal", "kind"]) {
      const field = byName("open_live_session")?.input[required] as
        | { safeParse(value: unknown): { success: boolean } }
        | undefined;
      expect(field?.safeParse(undefined).success, required).toBe(false);
    }
  });

  it("sends the target, role, goal and the three caps, and remembers the session", async () => {
    const body = captureBody("/live-sessions", () =>
      HttpResponse.json(liveSession(), { status: 201 }),
    );
    const result = await open({ role: "  staff ", goal: " Look for a missing role check " });
    expect(body()).toEqual({
      target_id: IDS.target,
      role: "staff",
      goal: "Look for a missing role check",
      kind: "browser",
      max_actions: 40,
      max_minutes: 15,
      max_cost_usd: 0.5,
    });
    expect(result.body.session).toMatchObject({
      id: IDS.liveSession,
      status: "open",
      actions_left: 40,
      max_minutes: 15,
      claim_status: "none",
    });
    expect(harness.session.state.liveSessions.get(IDS.liveSession)).toEqual({
      kind: "browser",
      targetId: IDS.target,
      actionsLeft: 40,
    });
  });

  it("uses the target selected with get_target", async () => {
    await harness.call("get_target", { target_id: IDS.target });
    const body = captureBody("/live-sessions", () =>
      HttpResponse.json(liveSession(), { status: 201 }),
    );
    await open({ target_id: undefined });
    expect(body()?.target_id).toBe(IDS.target);
  });

  it("asks for a target when the session has none", async () => {
    const result = await harness.call("open_live_session", { ...LIVE_OPEN_ARGS, target_id: undefined });
    expect(result.body.error.code).toBe("target_required");
    expect(requestsTo("POST", "/live-sessions")).toHaveLength(0);
  });

  it("refuses a production target before any request to the session route", async () => {
    mswServer.use(
      http.get(`${API}/targets/:targetId`, () =>
        HttpResponse.json({ ...target, id: IDS.productionTarget, tier: "production" }),
      ),
    );
    const result = await harness.call("open_live_session", { ...LIVE_OPEN_ARGS, target_id: IDS.productionTarget });
    expect(result.isError).toBe(true);
    expect(result.body.error.code).toBe("production_refused");
    expect(requestsTo("POST", "/live-sessions")).toHaveLength(0);
    expect(harness.session.state.liveSessions.size).toBe(0);
  });

  it.each([
    ["no caps", { max_actions: undefined, max_minutes: undefined, max_cost_usd: undefined }],
    ["101 actions", { max_actions: 101 }],
    ["zero actions", { max_actions: 0 }],
    ["31 minutes", { max_minutes: 31 }],
    ["a cost of zero", { max_cost_usd: 0 }],
    ["a cost of 3 dollars", { max_cost_usd: 3 }],
    ["a fractional action count", { max_actions: 2.5 }],
    ["a blank goal", { goal: "   " }],
    ["a blank role", { role: " " }],
    ["a goal of 1001 characters", { goal: "g".repeat(1001) }],
    ["an unknown kind", { kind: "voice" }],
  ] as Array<[string, Record<string, unknown>]>)("refuses %s before any request", async (_label, fields) => {
    const result = await harness.call("open_live_session", { ...LIVE_OPEN_ARGS, ...fields });
    expect(result.isError).toBe(true);
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("POST", "/live-sessions")).toHaveLength(0);
  });

  it.each([
    ["target_not_ready", 409],
    ["too_many_sessions", 409],
    ["production_refused", 409],
  ])("passes the API error %s on and remembers nothing", async (code, status) => {
    mswServer.use(
      http.post(`${API}/live-sessions`, () => HttpResponse.json(errorBody(code, "Refused"), { status })),
    );
    const result = await harness.call("open_live_session", LIVE_OPEN_ARGS);
    expect(result.body.error).toMatchObject({ code, status });
    expect(harness.session.state.liveSessions.size).toBe(0);
  });
});

describe("the guard of the session tools", () => {
  const calls: Array<[string, Record<string, unknown>]> = [
    ["live_act", { action: { kind: "read" } }],
    ["live_turn", { message: "Hello" }],
    ["live_check", { criteria: ["text: confirmed"] }],
    ["finish_live_session", { claim: null, assertion: null }],
  ];

  it.each(calls)("%s refuses a session this plugin never opened, without any request", async (name, fields) => {
    const result = await harness.call(name, { session_id: IDS.liveSession, ...fields });
    expect(result.isError).toBe(true);
    expect(result.body.error.code).toBe("no_open_session");
    expect(requestsTo("POST", `${SESSION}/actions`)).toHaveLength(0);
    expect(requestsTo("POST", `${SESSION}/turns`)).toHaveLength(0);
    expect(requestsTo("POST", `${SESSION}/check`)).toHaveLength(0);
    expect(requestsTo("POST", `${SESSION}/finish`)).toHaveLength(0);
  });

  it("refuses the id of another session than the one opened", async () => {
    await open();
    const result = await harness.call("live_act", {
      session_id: IDS.otherLiveSession,
      action: { kind: "read" },
    });
    expect(result.body.error.code).toBe("no_open_session");
  });

  it("does not open a session by reading it", async () => {
    await harness.call("get_live_session", { session_id: IDS.liveSession });
    await harness.call("list_live_sessions", {});
    expect(harness.session.state.liveSessions.size).toBe(0);
    const result = await harness.call("live_act", { session_id: IDS.liveSession, action: { kind: "read" } });
    expect(result.body.error.code).toBe("no_open_session");
  });

  it("forgets the session when the API says it is not open", async () => {
    await open();
    mswServer.use(
      http.post(`${API}/live-sessions/:id/actions`, () =>
        HttpResponse.json(errorBody("session_not_open", "The session expired"), { status: 409 }),
      ),
    );
    const refused = await harness.call("live_act", { session_id: IDS.liveSession, action: { kind: "read" } });
    expect(refused.body.error).toMatchObject({ code: "session_not_open", status: 409 });
    const next = await harness.call("live_act", { session_id: IDS.liveSession, action: { kind: "read" } });
    expect(next.body.error.code).toBe("no_open_session");
  });

  it("keeps a chat session away from live_act and a browser session away from live_turn", async () => {
    await open();
    const turn = await harness.call("live_turn", { session_id: IDS.liveSession, message: "Hello" });
    expect(turn.body.error.code).toBe("wrong_session_kind");
    const check = await harness.call("live_check", { session_id: IDS.liveSession, criteria: ["text: ok"] });
    expect(check.body.error.code).toBe("wrong_session_kind");

    await open({ kind: "chat" });
    const act = await harness.call("live_act", { session_id: IDS.liveSession, action: { kind: "read" } });
    expect(act.body.error.code).toBe("wrong_session_kind");
    expect(requestsTo("POST", `${SESSION}/actions`)).toHaveLength(0);
    expect(requestsTo("POST", `${SESSION}/turns`)).toHaveLength(0);
  });
});

describe("live_act", () => {
  const read = { session_id: IDS.liveSession, action: { kind: "read" } };

  it("sends the action as given and returns the observation with the actions left", async () => {
    await open();
    const body = captureBody("/live-sessions/:id/actions", () => HttpResponse.json(liveActionResult()));
    const action = { kind: "type", target: { role: "textbox", name: "Search", index: 1 }, text: "refund", submit: true };
    const result = await harness.call("live_act", { session_id: IDS.liveSession, action });
    expect(result.isError, result.text).toBe(false);
    expect(body()).toEqual({ action });
    expect(result.body).toMatchObject({
      session_id: IDS.liveSession,
      index: 1,
      ok: true,
      url: "http://app.test/reports",
      actions_left: 39,
      observation_truncated: false,
      console_errors: [],
    });
    expect(result.body.observation).toContain('heading "Reports"');
    expect(harness.session.state.liveSessions.get(IDS.liveSession)?.actionsLeft).toBe(39);
  });

  it.each([
    ["navigate", { kind: "navigate", url: "http://app.test/reports" }],
    ["click", { kind: "click", target: { role: "button", name: "Save" } }],
    ["read of one element", { kind: "read", target: { role: "heading", name: "" } }],
    ["read of the page", { kind: "read" }],
  ])("accepts a %s action", async (_label, action) => {
    await open();
    const result = await harness.call("live_act", { session_id: IDS.liveSession, action });
    expect(result.isError, result.text).toBe(false);
  });

  it.each([
    ["finish, which has its own tool", { kind: "finish", claim: null, assertion: null }],
    ["an unknown kind", { kind: "scroll" }],
    ["a click without a target", { kind: "click" }],
    ["a type without text", { kind: "type", target: { role: "textbox", name: "Search" } }],
    ["a type of 501 characters", { kind: "type", target: { role: "textbox", name: "Search" }, text: "t".repeat(501) }],
    ["a navigate with an empty url", { kind: "navigate", url: "" }],
    ["an extra key", { kind: "read", selector: "#app" }],
    ["an element without a role", { kind: "click", target: { role: "", name: "Save" } }],
    ["a negative index", { kind: "click", target: { role: "button", name: "Save", index: -1 } }],
  ])("refuses %s before any request", async (_label, action) => {
    await open();
    const result = await harness.call("live_act", { session_id: IDS.liveSession, action });
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("POST", `${SESSION}/actions`)).toHaveLength(0);
  });

  it("refuses the next action once the API said no actions are left", async () => {
    await open({ max_actions: 1 });
    answerAction({ actions_left: 0 });
    const last = await harness.call("live_act", read);
    expect(last.isError).toBe(false);
    expect(last.body.actions_left).toBe(0);
    const over = await harness.call("live_act", read);
    expect(over.isError).toBe(true);
    expect(over.body.error.code).toBe("actions_exhausted");
    expect(over.body.error.message).toContain("finish_live_session");
    expect(requestsTo("POST", `${SESSION}/actions`)).toHaveLength(1);
  });

  it("can still finish after the actions ran out", async () => {
    await open({ max_actions: 1 });
    answerAction({ actions_left: 0 });
    await harness.call("live_act", read);
    const result = await harness.call("finish_live_session", { session_id: IDS.liveSession, claim: null, assertion: null });
    expect(result.isError, result.text).toBe(false);
  });

  it("passes a failed action on as data", async () => {
    await open();
    answerAction({ ok: false, error: "No element with role button and name Save", observation: "" });
    const result = await harness.call("live_act", read);
    expect(result.isError).toBe(false);
    expect(result.body).toMatchObject({ ok: false, error: "No element with role button and name Save" });
  });

  it("redacts tokens, emails, passwords and keys of the page", async () => {
    await open();
    const jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r";
    answerAction({
      observation: [
        `Signed in as guest.user@hotel.example.test`,
        `Authorization: Bearer abc.def-123_xyz`,
        `session ${TOKEN}`,
        `jwt ${jwt}`,
        `password: hunter2hunter2`,
        `api_key = sk-live-4f9a7c21b8d0`,
        `postgres://app_user:p4ss-w0rd-9f3@db.example.test/app`,
        `link http://app.test/reset?token=abc123def456&page=2`,
        `button "Save changes"`,
      ].join("\n"),
      url: "http://app.test/reset?token=abc123def456",
    });
    const result = await harness.call("live_act", read);
    for (const secret of [
      "guest.user@hotel.example.test",
      "abc.def-123_xyz",
      TOKEN,
      jwt,
      "hunter2hunter2",
      "sk-live-4f9a7c21b8d0",
      "p4ss-w0rd-9f3",
      "abc123def456",
    ]) {
      expect(result.text, secret).not.toContain(secret);
    }
    expect(result.body.observation).toContain('button "Save changes"');
    expect(result.body.observation).toContain("page=2");
    expect(result.body.url).toBe("http://app.test/reset?token=[redacted]");
  });

  it("keeps ordinary page text readable", async () => {
    await open();
    answerAction({ observation: 'heading "Invoice 2026-10"\nstatus: Password required\nbutton "Save"' });
    const result = await harness.call("live_act", read);
    expect(result.body.observation).toBe('heading "Invoice 2026-10"\nstatus: Password required\nbutton "Save"');
  });

  it("cuts a long observation at 12000 characters and says so", async () => {
    await open();
    answerAction({ observation: "x".repeat(OBSERVATION_MAX_CHARS + 5000) });
    const result = await harness.call("live_act", read);
    const observation = result.body.observation as string;
    expect(result.body.observation_truncated).toBe(true);
    expect(observation.startsWith("x".repeat(OBSERVATION_MAX_CHARS))).toBe(true);
    expect(observation.slice(OBSERVATION_MAX_CHARS)).toMatch(/\[observation truncated: 5000 more characters were not returned\]/);
  });

  it("does not cut an observation of exactly 12000 characters", async () => {
    await open();
    answerAction({ observation: "y".repeat(OBSERVATION_MAX_CHARS) });
    const result = await harness.call("live_act", read);
    expect(result.body.observation_truncated).toBe(false);
    expect(result.body.observation).toHaveLength(OBSERVATION_MAX_CHARS);
  });

  it("keeps the cut on a whole character", async () => {
    await open();
    answerAction({ observation: `${"a".repeat(OBSERVATION_MAX_CHARS - 1)}😀tail` });
    const result = await harness.call("live_act", read);
    expect(result.body.observation).not.toMatch(/[\ud800-\udbff](?![\udc00-\udfff])/);
  });

  it("lists at most 20 console errors, redacted and cut", async () => {
    await open();
    answerAction({
      console_errors: Array.from({ length: 30 }, (_, index) => `TypeError ${index} for guest.user@hotel.example.test ${"e".repeat(2000)}`),
    });
    const result = await harness.call("live_act", read);
    expect(result.body.console_errors).toHaveLength(20);
    expect(result.body.console_errors_total).toBe(30);
    expect(result.text).not.toContain("guest.user@hotel.example.test");
    expect(Buffer.byteLength(result.body.console_errors[0])).toBeLessThanOrEqual(700);
  });

  it("never writes an observation to the log", async () => {
    await open();
    answerAction({ observation: "secret-looking-page-text-0451 and guest.user@hotel.example.test" });
    await harness.call("live_act", read);
    const logText = JSON.stringify(harness.logs);
    expect(logText).not.toContain("secret-looking-page-text-0451");
    expect(logText).not.toContain("guest.user@hotel.example.test");
  });
});

describe("live_turn", () => {
  it("sends the message and returns the answer, the tools and the cards", async () => {
    await open({ kind: "chat" });
    const body = captureBody("/live-sessions/:id/turns", () => HttpResponse.json(liveTurnResult()));
    const result = await harness.call("live_turn", { session_id: IDS.liveSession, message: "My AC is broken" });
    expect(result.isError, result.text).toBe(false);
    expect(body()).toEqual({ message: "My AC is broken" });
    expect(result.body).toMatchObject({
      index: 1,
      answer: "Your request is booked for tomorrow.",
      answer_truncated: false,
      tools: [{ name: "create_request", arguments: { room: "1204" } }],
      cards: [],
      error: null,
    });
  });

  it("redacts the answer, cuts it and cuts the tool payload", async () => {
    await open({ kind: "chat" });
    mswServer.use(
      http.post(`${API}/live-sessions/:id/turns`, () =>
        HttpResponse.json(
          liveTurnResult({
            answer: `Your login is guest.user@hotel.example.test and Bearer abc.def-123_xyz ${"a".repeat(20_000)}`,
            tools: [{ name: "lookup", arguments: { email: "guest.user@hotel.example.test", filler: "f".repeat(50_000) } }],
          }),
        ),
      ),
    );
    const result = await harness.call("live_turn", { session_id: IDS.liveSession, message: "Who am I?" });
    expect(result.text).not.toContain("guest.user@hotel.example.test");
    expect(result.text).not.toContain("abc.def-123_xyz");
    expect(result.body.answer_truncated).toBe(true);
    expect(result.body.tools_truncated).toBe(true);
    expect(result.body.answer).toMatch(/\[answer truncated: \d+ more characters were not returned\]$/);
  });

  it.each([
    ["an empty message", ""],
    ["a blank message", "   "],
    ["a message of 2001 characters", "m".repeat(2001)],
  ])("refuses %s before any request", async (_label, message) => {
    await open({ kind: "chat" });
    const result = await harness.call("live_turn", { session_id: IDS.liveSession, message });
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("POST", `${SESSION}/turns`)).toHaveLength(0);
  });
});

describe("live_check", () => {
  const criteria = ["tool: create_request", "text: not refund", 'judge: no promised repair time', 'db: maintenance_requests {"room": "1204"} min_rows=1'];

  it("sends the criteria and returns one result each with the judge note", async () => {
    await open({ kind: "chat" });
    const body = captureBody("/live-sessions/:id/check", () => HttpResponse.json(liveCheckResult()));
    const result = await harness.call("live_check", { session_id: IDS.liveSession, criteria });
    expect(result.isError, result.text).toBe(false);
    expect(body()).toEqual({ criteria: criteria.map((source) => ({ source })) });
    expect(result.body.passed).toBe(false);
    expect(result.body.results).toHaveLength(2);
    expect(result.body.results[1]).toMatchObject({ status: "uncertain" });
    expect(result.body.note).toMatch(/judge criteria are not decided by Tessa's models/);
  });

  it.each([
    ["no criteria", []],
    ["21 criteria", Array.from({ length: 21 }, () => "text: ok")],
    ["a criterion without a kind", ["the answer is polite"]],
    ["a criterion that is only a prefix", ["tool:  "]],
    ["a criterion of 501 characters", [`text: ${"t".repeat(500)}`]],
  ])("refuses %s before any request", async (_label, list) => {
    await open({ kind: "chat" });
    const result = await harness.call("live_check", { session_id: IDS.liveSession, criteria: list });
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("POST", `${SESSION}/check`)).toHaveLength(0);
  });
});

describe("finish_live_session", () => {
  const claim = "A guest can open the staff report";
  const assertion = { check: "text_contains", value: "Revenue by guest" };

  it("sends the claim, the assertion and the scenario fields and reports what replay said", async () => {
    await open();
    const body = captureBody("/live-sessions/:id/finish", () =>
      HttpResponse.json(liveSession({ status: "finished", claim, claim_status: "confirmed", finding_id: IDS.finding })),
    );
    const result = await harness.call("finish_live_session", {
      session_id: IDS.liveSession,
      claim: ` ${claim} `,
      assertion,
      save_as_scenario: true,
      scenario_title: " Guest opens the staff report ",
    });
    expect(result.isError, result.text).toBe(false);
    expect(body()).toEqual({
      claim,
      assertion,
      save_as_scenario: true,
      scenario_title: "Guest opens the staff report",
    });
    expect(result.body.confirmed).toBe(true);
    expect(result.body.session).toMatchObject({ status: "finished", claim_status: "confirmed", finding_id: IDS.finding });
  });

  it("finishes with nothing found and closes the session for the other tools", async () => {
    await open();
    const body = captureBody("/live-sessions/:id/finish", () =>
      HttpResponse.json(liveSession({ status: "finished" })),
    );
    const result = await harness.call("finish_live_session", { session_id: IDS.liveSession, claim: null, assertion: null });
    expect(body()).toEqual({ claim: null, assertion: null, save_as_scenario: false });
    expect(result.body.confirmed).toBe(false);
    expect(result.body.session.claim_status).toBe("none");
    expect(harness.session.state.liveSessions.size).toBe(0);
    const after = await harness.call("live_act", { session_id: IDS.liveSession, action: { kind: "read" } });
    expect(after.body.error.code).toBe("no_open_session");
  });

  it("reports a claim that replay did not confirm without a finding", async () => {
    await open();
    mswServer.use(
      http.post(`${API}/live-sessions/:id/finish`, () =>
        HttpResponse.json(liveSession({ status: "finished", claim, claim_status: "not_confirmed" })),
      ),
    );
    const result = await harness.call("finish_live_session", { session_id: IDS.liveSession, claim, assertion });
    expect(result.body.confirmed).toBe(false);
    expect(result.body.session).toMatchObject({ claim_status: "not_confirmed", finding_id: null });
  });

  it.each([
    ["a claim without an assertion", { claim, assertion: null }],
    ["an assertion without a claim", { claim: null, assertion }],
    ["a check a snapshot cannot decide", { claim, assertion: { check: "db_row", value: "x" } }],
    ["an empty assertion value", { claim, assertion: { check: "console", value: "" } }],
    ["a claim of 1001 characters", { claim: "c".repeat(1001), assertion }],
    ["a blank claim", { claim: "  ", assertion }],
    ["save_as_scenario without a title", { claim: null, assertion: null, save_as_scenario: true }],
  ])("refuses %s before any request", async (_label, fields) => {
    await open();
    const result = await harness.call("finish_live_session", { session_id: IDS.liveSession, ...fields });
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("POST", `${SESSION}/finish`)).toHaveLength(0);
    expect(harness.session.state.liveSessions.has(IDS.liveSession)).toBe(true);
  });

  it("accepts every check a snapshot can decide", async () => {
    for (const check of ["text_contains", "text_not_contains", "console", "dom_state"]) {
      await open();
      const result = await harness.call("finish_live_session", {
        session_id: IDS.liveSession,
        claim,
        assertion: { check, value: "x" },
      });
      expect(result.isError, check).toBe(false);
    }
  });
});

describe("get_live_session", () => {
  it("returns the session with its steps, without opening it for the tools", async () => {
    const result = await harness.call("get_live_session", { session_id: IDS.liveSession });
    expect(result.isError).toBe(false);
    expect(result.body.session).toMatchObject({ status: "open", actions_used: 2, actions_left: 38, steps_total: 2, steps_truncated: false });
    expect(result.body.session.steps).toHaveLength(2);
    expect(result.body.session.steps[0]).toMatchObject({ index: 1, kind: "action", ok: true });
    expect(requestsTo("GET", SESSION)).toHaveLength(1);
  });

  it("keeps the last 50 steps and says so", async () => {
    mswServer.use(
      http.get(`${API}/live-sessions/:id`, () =>
        HttpResponse.json(liveSession({ steps: Array.from({ length: 80 }, (_, index) => liveStep(index + 1)) })),
      ),
    );
    const result = await harness.call("get_live_session", { session_id: IDS.liveSession });
    expect(result.body.session.steps).toHaveLength(50);
    expect(result.body.session.steps[0].index).toBe(31);
    expect(result.body.session).toMatchObject({ steps_total: 80, steps_truncated: true });
  });

  it("refreshes the actions left of an open session and drops one that ended", async () => {
    await open();
    await harness.call("get_live_session", { session_id: IDS.liveSession });
    expect(harness.session.state.liveSessions.get(IDS.liveSession)?.actionsLeft).toBe(38);
    mswServer.use(
      http.get(`${API}/live-sessions/:id`, () => HttpResponse.json(liveSession({ status: "capped", actions_used: 40 }))),
    );
    await harness.call("get_live_session", { session_id: IDS.liveSession });
    expect(harness.session.state.liveSessions.size).toBe(0);
  });

  it("redacts the urls and summaries of the steps", async () => {
    mswServer.use(
      http.get(`${API}/live-sessions/:id`, () =>
        HttpResponse.json(
          liveSession({
            last_url: "http://app.test/x?token=abc123def456",
            steps: [liveStep(1, { summary: "type textbox Email: guest.user@hotel.example.test", url: "http://app.test/x?code=987654321" })],
          }),
        ),
      ),
    );
    const result = await harness.call("get_live_session", { session_id: IDS.liveSession });
    for (const secret of ["abc123def456", "guest.user@hotel.example.test", "987654321"]) {
      expect(result.text, secret).not.toContain(secret);
    }
  });
});

describe("list_live_sessions", () => {
  it("lists without steps and sends no filter by default", async () => {
    const result = await harness.call("list_live_sessions", {});
    expect(result.isError).toBe(false);
    const [request] = requestsTo("GET", "/live-sessions");
    expect(request?.search).toBe("");
    expect(result.body.has_more).toBe(false);
    expect(result.body.sessions).toHaveLength(1);
    expect(result.body.sessions[0]).toMatchObject({ id: IDS.liveSession, status: "open" });
    expect(result.body.sessions[0]).not.toHaveProperty("steps");
  });

  it("sends the target and the status, and follows the selected target", async () => {
    await harness.call("list_live_sessions", { target_id: IDS.target, status: "capped" });
    const query = new URLSearchParams(requestsTo("GET", "/live-sessions")[0]?.search);
    expect(query.get("target_id")).toBe(IDS.target);
    expect(query.get("status")).toBe("capped");

    resetSeen();
    await harness.call("get_target", { target_id: IDS.target });
    await harness.call("list_live_sessions", {});
    expect(new URLSearchParams(requestsTo("GET", "/live-sessions")[0]?.search).get("target_id")).toBe(IDS.target);
  });

  it("refuses an unknown status", async () => {
    const result = await harness.call("list_live_sessions", { status: "running" });
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("GET", "/live-sessions")).toHaveLength(0);
  });

  it("cuts the list at 30 and says there are more", async () => {
    mswServer.use(
      http.get(`${API}/live-sessions`, () =>
        HttpResponse.json({ items: Array.from({ length: 80 }, () => liveSession()), next_cursor: null, total: 80 }),
      ),
    );
    const result = await harness.call("list_live_sessions", {});
    expect(result.body.sessions).toHaveLength(30);
    expect(result.body.has_more).toBe(true);
  });

  it("cuts a long goal in the list", async () => {
    mswServer.use(
      http.get(`${API}/live-sessions`, () =>
        HttpResponse.json({ items: [liveSession({ goal: "g".repeat(900) })], next_cursor: null, total: 1 }),
      ),
    );
    const result = await harness.call("list_live_sessions", {});
    expect(result.body.sessions[0].goal).toMatch(/^g{200}\n\[goal truncated: 700 more characters were not returned\]$/);
  });
});
