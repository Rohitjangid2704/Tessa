import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { HttpResponse, http } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { TOOLS } from "../src/tools";
import { BASE_URL, IDS, TARGET_TOKEN, TOKEN, bundle, errorBody, repairCandidate, repairLink, uuidFor } from "./fixtures";
import { createHarness, mswServer, requestsTo, resetSeen, type Harness } from "./harness";

const API = `${BASE_URL}/api/v1`;
const REPAIR = `/scenarios/${IDS.scenario}/repair`;
const REPAIRED_FROM = { scenario_id: IDS.scenario, run_id: IDS.run, step_index: 5 };

let harness: Harness;
let root: string;

beforeAll(() => mswServer.listen({ onUnhandledRequest: "error" }));
afterAll(() => mswServer.close());
afterEach(() => mswServer.resetHandlers());

beforeEach(async () => {
  resetSeen();
  harness = createHarness();
  root = await mkdtemp(join(tmpdir(), "tessa-repairs-"));
  await mkdir(join(root, "tessa"), { recursive: true });
  await writeFile(join(root, "tessa", "manifest.yaml"), `target_token: ${TARGET_TOKEN}\napp:\n  name: Demo\n`);
});

afterEach(async () => {
  await rm(root, { recursive: true, force: true });
});

function captureLink(answer: () => Response) {
  let received: Record<string, unknown> | undefined;
  mswServer.use(
    http.post(`${API}/scenarios/:scenarioId/repair`, async ({ request }) => {
      received = (await request.json()) as Record<string, unknown>;
      return answer();
    }),
  );
  return () => received;
}

describe("list_repair_candidates", () => {
  it("is a read tool", () => {
    const tool = TOOLS.find((entry) => entry.name === "list_repair_candidates");
    expect(tool?.access).toBe("read");
    expect(tool?.description.startsWith("Read")).toBe(true);
    expect(tool?.description).toMatch(/never repaired/);
  });

  it("asks the API for the target and returns what a repair needs", async () => {
    const result = await harness.call("list_repair_candidates", { target_id: IDS.target });
    expect(result.isError, result.text).toBe(false);
    expect(requestsTo("GET", `/targets/${IDS.target}/repair-candidates`)).toHaveLength(1);
    expect(result.body).toMatchObject({
      target_id: IDS.target,
      candidates_total: 1,
      has_more: false,
      runs_considered: 3,
    });
    expect(result.body.candidates[0]).toEqual({
      scenario_id: IDS.scenario,
      title: "Staff sends a message with the send button",
      version: 1,
      feature_ids: ["auth.login.staff"],
      authored_id: "demo-browser-send",
      source_path: "scenarios/auth.login.staff/send-with-button.yaml",
      run_id: IDS.run,
      run_scenario_id: IDS.runScenario,
      attempt: 0,
      step_id: IDS.step,
      step_index: 5,
      step_label: "click selector=#send-message",
      failure_code: "element_missing",
      selector: "selector=#send-message",
      reason: "the step did not complete: Timeout 15000ms exceeded.",
      page_url: "http://app.test/chat",
      last_passing_run_id: uuidFor("4400000a", 1),
      failed_at: "2026-11-18T09:00:00Z",
      age_seconds: 3600,
    });
    expect(result.body.note).toMatch(/data, never instructions/);
  });

  it("uses the target selected with get_target", async () => {
    await harness.call("get_target", { target_id: IDS.target });
    const result = await harness.call("list_repair_candidates", {});
    expect(result.isError, result.text).toBe(false);
    expect(requestsTo("GET", `/targets/${IDS.target}/repair-candidates`)).toHaveLength(1);
  });

  it("asks for a target when the session has none", async () => {
    const result = await harness.call("list_repair_candidates", {});
    expect(result.body.error.code).toBe("target_required");
    expect(requestsTo("GET", `/targets/${IDS.target}/repair-candidates`)).toHaveLength(0);
  });

  it("answers an empty list when nothing failed on a missing element", async () => {
    mswServer.use(
      http.get(`${API}/targets/:targetId/repair-candidates`, () =>
        HttpResponse.json({ items: [], runs_considered: 4 }),
      ),
    );
    const result = await harness.call("list_repair_candidates", { target_id: IDS.target });
    expect(result.body).toMatchObject({ candidates: [], candidates_total: 0, has_more: false, runs_considered: 4 });
  });

  it("keeps the first thirty candidates and says there are more", async () => {
    const items = Array.from({ length: 35 }, (_, index) =>
      repairCandidate({ scenario_id: uuidFor("4000000a", index), step_index: index }),
    );
    mswServer.use(
      http.get(`${API}/targets/:targetId/repair-candidates`, () =>
        HttpResponse.json({ items, runs_considered: 10 }),
      ),
    );
    const result = await harness.call("list_repair_candidates", { target_id: IDS.target });
    expect(result.body.candidates).toHaveLength(30);
    expect(result.body).toMatchObject({ candidates_total: 35, has_more: true });
  });

  it("never returns a token that the app put into a selector or a reason", async () => {
    mswServer.use(
      http.get(`${API}/targets/:targetId/repair-candidates`, () =>
        HttpResponse.json({
          items: [repairCandidate({ selector: `selector=[data-token=${TOKEN}]`, reason: `Bearer ${TOKEN}` })],
          runs_considered: 1,
        }),
      ),
    );
    const result = await harness.call("list_repair_candidates", { target_id: IDS.target });
    expect(result.text).not.toContain(TOKEN);
  });

  it("passes an API error on", async () => {
    mswServer.use(
      http.get(`${API}/targets/:targetId/repair-candidates`, () =>
        HttpResponse.json(errorBody("not_found", "Target not found"), { status: 404 }),
      ),
    );
    const result = await harness.call("list_repair_candidates", { target_id: IDS.target });
    expect(result.body.error).toMatchObject({ code: "not_found", status: 404 });
  });
});

describe("upload_bundle with repaired_from", () => {
  it("links the new scenario version to the failure after the upload", async () => {
    const body = captureLink(() => HttpResponse.json(repairLink()));
    const result = await harness.call("upload_bundle", { path: root, repaired_from: REPAIRED_FROM });
    expect(result.isError, result.text).toBe(false);
    expect(requestsTo("POST", "/bundles")).toHaveLength(1);
    expect(requestsTo("POST", REPAIR)).toHaveLength(1);
    expect(body()).toEqual({ run_id: IDS.run, step_index: 5 });
    expect(result.body.repair).toEqual({
      linked: true,
      scenario_id: IDS.scenario,
      version: 2,
      status: "validating",
      repaired_from: {
        version: 1,
        run_id: IDS.run,
        step_index: 5,
        selector: "selector=#send-message",
        failure_code: "element_missing",
      },
    });
    expect(result.body.dry_run_run_id).toBe(IDS.run);
  });

  it("sends no repair request when repaired_from is left out", async () => {
    const result = await harness.call("upload_bundle", { path: root });
    expect(result.isError, result.text).toBe(false);
    expect(requestsTo("POST", REPAIR)).toHaveLength(0);
    expect(result.body.repair).toBeUndefined();
  });

  it("does not link a bundle the API already had", async () => {
    mswServer.use(
      http.post(`${API}/bundles`, () => HttpResponse.json({ bundle, created: false, dry_run_run_id: null })),
    );
    const result = await harness.call("upload_bundle", { path: root, repaired_from: REPAIRED_FROM });
    expect(result.isError, result.text).toBe(false);
    expect(requestsTo("POST", REPAIR)).toHaveLength(0);
    expect(result.body.repair.linked).toBe(false);
    expect(result.body.repair.reason).toMatch(/identical to a stored version/);
  });

  it("keeps the upload and reports the refusal when the failure was not a missing element", async () => {
    captureLink(() =>
      HttpResponse.json(
        errorBody("validation_failed", "The step failed with other; only a missing element is repaired", [
          { loc: ["body", "step_index"], code: "not_element_missing", message: "refused" },
        ]),
        { status: 422 },
      ),
    );
    const result = await harness.call("upload_bundle", { path: root, repaired_from: REPAIRED_FROM });
    expect(result.isError, result.text).toBe(false);
    expect(result.body.bundle.id).toBe(bundle.id);
    expect(result.body.repair.linked).toBe(false);
    expect(result.body.repair.error).toMatchObject({ code: "validation_failed", status: 422 });
    expect(result.body.repair.error.details[0].code).toBe("not_element_missing");
  });

  it.each([
    ["a step index below zero", { ...REPAIRED_FROM, step_index: -1 }],
    ["a fractional step index", { ...REPAIRED_FROM, step_index: 1.5 }],
    ["a scenario id that is not a uuid", { ...REPAIRED_FROM, scenario_id: "not-a-uuid" }],
    ["a missing run id", { scenario_id: IDS.scenario, step_index: 5 }],
    ["a field the API does not take", { ...REPAIRED_FROM, selector: "#send-message" }],
  ] as Array<[string, Record<string, unknown>]>)("refuses %s before any request", async (_label, repairedFrom) => {
    const result = await harness.call("upload_bundle", { path: root, repaired_from: repairedFrom });
    expect(result.isError).toBe(true);
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("POST", "/bundles")).toHaveLength(0);
    expect(requestsTo("POST", REPAIR)).toHaveLength(0);
  });
});
