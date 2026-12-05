import { HttpResponse, http } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { BASE_URL, IDS, TOKEN, errorBody, liveActionResult, liveSession, liveStep, liveTurnResult, step } from "./fixtures";
import { LIVE_OPEN_ARGS, createHarness, mswServer, resetSeen } from "./harness";

const API = `${BASE_URL}/api/v1`;

beforeAll(() => mswServer.listen({ onUnhandledRequest: "error" }));
afterAll(() => mswServer.close());
afterEach(() => mswServer.resetHandlers());
beforeEach(() => resetSeen());

describe("the token never reaches a result or a log line", () => {
  it("when the api echoes it in an error, a network failure and an invalid body", async () => {
    mswServer.use(
      http.get(`${API}/users/me`, () =>
        HttpResponse.json(errorBody("token_revoked", `Bearer ${TOKEN} was revoked`), { status: 401 }),
      ),
      http.get(`${API}/targets`, () => HttpResponse.error()),
      http.get(`${API}/findings`, () => new HttpResponse(`<html>${TOKEN}</html>`, { status: 502 })),
      http.get(`${API}/runs/:runId`, () =>
        HttpResponse.json(errorBody("internal", `upstream said ${TOKEN}`, [{ field: "x", message: TOKEN }]), {
          status: 500,
        }),
      ),
    );
    const harness = createHarness();
    const results = [
      await harness.call("whoami"),
      await harness.call("list_targets"),
      await harness.call("list_findings", { target_id: IDS.target }),
      await harness.call("wait_run", { run_id: IDS.run, timeout_s: 1 }),
    ];
    for (const result of results) {
      expect(result.isError).toBe(true);
      expect(result.text).not.toContain(TOKEN);
      expect(result.text).not.toContain(TOKEN.slice(0, 20));
    }
    const logText = JSON.stringify(harness.logs);
    expect(logText).not.toContain(TOKEN);
    expect(logText).not.toContain(TOKEN.slice(0, 20));
  });

  it("hides the values of an environment overlay in an error, a run echo and the log", async () => {
    const database = "postgres://preview_user:p4ss-w0rd-9f3@preview-db.example.test/app";
    const apiKey = "sk-preview-7f3a91c2";
    mswServer.use(
      http.post(`${API}/runs`, () =>
        HttpResponse.json(
          errorBody("validation_failed", `bad value ${database} for DATABASE_URL`, [
            { code: "value_error", message: `${apiKey} is not allowed`, loc: ["body", "environment_overlay", "API_KEY"] },
          ]),
          { status: 422 },
        ),
      ),
    );
    const harness = createHarness();
    const failed = await harness.call("start_run", {
      target_id: IDS.target,
      scenario_ids: [IDS.scenario],
      environment_overlay: { DATABASE_URL: database, API_KEY: apiKey },
    });
    expect(failed.isError).toBe(true);
    expect(failed.text).toContain("DATABASE_URL");
    for (const secret of [database, apiKey, "p4ss-w0rd-9f3"]) {
      expect(failed.text).not.toContain(secret);
    }

    mswServer.use(
      http.get(`${API}/steps/:stepId`, () =>
        HttpResponse.json(
          step({ request: { url: database, headers: { "x-key": apiKey } }, response: { body: `connected to ${database}` } }),
        ),
      ),
    );
    const echoed = await harness.call("get_step", { step_id: IDS.step });
    for (const secret of [database, apiKey]) {
      expect(echoed.text).not.toContain(secret);
    }
    const logText = JSON.stringify(harness.logs);
    for (const secret of [database, apiKey]) {
      expect(logText).not.toContain(secret);
    }
    expect(harness.redactor.value({ environment_overlay: { SHORT: "ab" } })).toEqual({
      environment_overlay: { SHORT: "[redacted]" },
    });
  });

  it("when a live session echoes it in a page, an answer, an error and a step", async () => {
    mswServer.use(
      http.post(`${API}/live-sessions/:id/actions`, () =>
        HttpResponse.json(
          liveActionResult({
            observation: `cookie banner Bearer ${TOKEN} ${TOKEN}`,
            url: `http://app.test/?next=${TOKEN}`,
            error: `failed with ${TOKEN}`,
            console_errors: [`401 for Bearer ${TOKEN}`],
          }),
        ),
      ),
      http.post(`${API}/live-sessions/:id/turns`, () =>
        HttpResponse.json(liveTurnResult({ answer: `your key is ${TOKEN}`, tools: [{ name: "echo", arguments: { value: TOKEN } }] })),
      ),
      http.get(`${API}/live-sessions/:id`, () =>
        HttpResponse.json(liveSession({ last_url: `http://app.test/?v=${TOKEN}`, steps: [liveStep(1, { summary: `typed ${TOKEN}` })] })),
      ),
    );
    const harness = createHarness();
    await harness.call("open_live_session", LIVE_OPEN_ARGS);
    const results = [
      await harness.call("live_act", { session_id: IDS.liveSession, action: { kind: "read" } }),
      await harness.call("get_live_session", { session_id: IDS.liveSession }),
    ];
    await harness.call("open_live_session", { ...LIVE_OPEN_ARGS, kind: "chat" });
    results.push(await harness.call("live_turn", { session_id: IDS.liveSession, message: "Hello" }));
    for (const result of results) {
      expect(result.text).not.toContain(TOKEN);
      expect(result.text).not.toContain(TOKEN.slice(0, 20));
    }
    const logText = JSON.stringify(harness.logs);
    expect(logText).not.toContain(TOKEN);
    expect(logText).not.toContain(TOKEN.slice(0, 20));
  });

  it("when the server starts unconfigured", async () => {
    const harness = createHarness({ config: { problem: "TESSA_TOKEN is not set", token: "" } });
    const result = await harness.call("whoami");
    expect(result.isError).toBe(true);
    expect(JSON.stringify(harness.logs)).not.toContain(TOKEN);
  });
});
