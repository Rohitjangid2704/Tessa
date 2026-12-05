import { HttpResponse, http } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { TOOLS } from "../src/tools";
import { RUN_BATCH_SIZE } from "../src/tools/impact";
import { BASE_URL, IDS, errorBody, impactFixture, uuidFor } from "./fixtures";
import { createHarness, mswServer, requestsTo, resetSeen, type Harness } from "./harness";

const API = `${BASE_URL}/api/v1`;
const IMPACT_PATH = `/targets/${IDS.target}/impact`;

let harness: Harness;

beforeAll(() => mswServer.listen({ onUnhandledRequest: "error" }));
afterAll(() => mswServer.close());
afterEach(() => mswServer.resetHandlers());

beforeEach(() => {
  resetSeen();
  harness = createHarness();
});

function answerWith(body: Record<string, unknown>) {
  let received: Record<string, unknown> | undefined;
  mswServer.use(
    http.post(`${API}/targets/:targetId/impact`, async ({ request }) => {
      received = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json(body);
    }),
  );
  return () => received;
}

describe("map_changes", () => {
  it("is a read tool, because it saves and starts nothing", () => {
    const tool = TOOLS.find((entry) => entry.name === "map_changes");
    expect(tool?.access).toBe("read");
    expect(tool?.description.startsWith("Read")).toBe(true);
  });

  it("sends the trimmed paths and the default limit and returns the mapping", async () => {
    const body = answerWith(impactFixture());
    const result = await harness.call("map_changes", {
      target_id: IDS.target,
      paths: [" app/billing/invoice.py ", "docs/readme.md"],
    });
    expect(result.isError, result.text).toBe(false);
    expect(body()).toEqual({ paths: ["app/billing/invoice.py", "docs/readme.md"], limit: 40 });
    expect(result.body).toMatchObject({
      target_id: IDS.target,
      bundle_id: IDS.bundle,
      feature_ids: ["billing.invoices", "rooms.list"],
      unmapped_paths: ["docs/readme.md"],
      scenario_ids_total: 3,
      total_scenarios: 3,
      truncated: false,
      fallback: "none",
      unscoped_reason: null,
      lists_truncated: false,
    });
    expect(result.body.features).toEqual([
      { feature_id: "billing.invoices", matched_paths: ["app/billing/invoice.py"], matched_paths_total: 1 },
      { feature_id: "rooms.list", matched_paths: ["app/rooms/models.py", "app/routes/rooms.py"], matched_paths_total: 2 },
    ]);
    expect(result.body.scenario_batches).toEqual([[uuidFor("4000000a", 1), uuidFor("4000000a", 2), uuidFor("4000000a", 3)]]);
    expect(result.body.scenario_count_by_feature).toEqual({ "billing.invoices": 1, "rooms.list": 2 });
    expect(requestsTo("POST", IMPACT_PATH)).toHaveLength(1);
  });

  it("passes the limit on", async () => {
    const body = answerWith(impactFixture());
    await harness.call("map_changes", { target_id: IDS.target, paths: ["a.py"], limit: 200 });
    expect(body()).toEqual({ paths: ["a.py"], limit: 200 });
  });

  it("uses the target selected with get_target", async () => {
    await harness.call("get_target", { target_id: IDS.target });
    const result = await harness.call("map_changes", { paths: ["a.py"] });
    expect(result.isError, result.text).toBe(false);
    expect(requestsTo("POST", IMPACT_PATH)).toHaveLength(1);
  });

  it("asks for a target when the session has none", async () => {
    const result = await harness.call("map_changes", { paths: ["a.py"] });
    expect(result.isError).toBe(true);
    expect(result.body.error.code).toBe("target_required");
    expect(requestsTo("POST", IMPACT_PATH)).toHaveLength(0);
  });

  it.each([
    ["no paths", { paths: [] }],
    ["a blank path", { paths: ["  "] }],
    ["an empty path", { paths: [""] }],
    ["a path of 501 characters", { paths: ["p".repeat(501)] }],
    ["2001 paths", { paths: Array.from({ length: 2001 }, (_, index) => `f${index}.py`) }],
    ["a limit of zero", { paths: ["a.py"], limit: 0 }],
    ["a limit of 201", { paths: ["a.py"], limit: 201 }],
    ["a limit with a fraction", { paths: ["a.py"], limit: 1.5 }],
    ["a target that is not a uuid", { paths: ["a.py"], target_id: "not-a-uuid" }],
  ] as Array<[string, Record<string, unknown>]>)("refuses %s before any request", async (_label, fields) => {
    const result = await harness.call("map_changes", { target_id: IDS.target, ...fields });
    expect(result.isError).toBe(true);
    expect(result.body.error.code).toBe("invalid_arguments");
    expect(requestsTo("POST", IMPACT_PATH)).toHaveLength(0);
  });

  it("accepts 2000 paths of 500 characters", async () => {
    const paths = Array.from({ length: 2000 }, (_, index) => `${"d/".repeat(247)}${String(index).padStart(5, "0")}`);
    const body = answerWith(impactFixture());
    const result = await harness.call("map_changes", { target_id: IDS.target, paths });
    expect(result.isError, result.text.slice(0, 500)).toBe(false);
    expect((body()?.paths as string[]).length).toBe(2000);
  });

  it("groups the scenario ids in batches of at most 50 for a subset run", async () => {
    const ids = Array.from({ length: 120 }, (_, index) => uuidFor("4000000a", index));
    answerWith(impactFixture({ scenario_ids: ids, total_scenarios: 150, truncated: true }));
    const result = await harness.call("map_changes", { target_id: IDS.target, paths: ["a.py"], limit: 120 });
    const batches = result.body.scenario_batches as string[][];
    expect(RUN_BATCH_SIZE).toBe(50);
    expect(batches.map((batch) => batch.length)).toEqual([50, 50, 20]);
    expect(batches.flat()).toEqual(ids);
    expect(result.body).toMatchObject({ truncated: true, total_scenarios: 150, scenario_ids_total: 120 });
  });

  it("reports the smoke tier fallback and its reason as returned", async () => {
    answerWith(
      impactFixture({
        feature_ids: [],
        features: [],
        unmapped_paths: [],
        fallback: "smoke_tier",
        unscoped_reason: "No feature of the bundle lists code patterns, so the changed files cannot be mapped to features",
        note: "smoke tier",
      }),
    );
    const result = await harness.call("map_changes", { target_id: IDS.target, paths: ["a.py"] });
    expect(result.body.fallback).toBe("smoke_tier");
    expect(result.body.unscoped_reason).toContain("code patterns");
    expect(result.body.feature_ids).toEqual([]);
    expect(result.body.scenario_batches).toHaveLength(1);
  });

  it("cuts long lists and says so", async () => {
    const features = Array.from({ length: 40 }, (_, index) => ({
      feature_id: `area.feature_${index}`,
      matched_paths: Array.from({ length: 10 }, (_, path) => `app/f${index}/p${path}.py`),
    }));
    answerWith(
      impactFixture({
        feature_ids: features.map((feature) => feature.feature_id),
        features,
        unmapped_paths: Array.from({ length: 80 }, (_, index) => `other/${index}.md`),
        scenario_count_by_feature: Object.fromEntries(features.map((feature) => [feature.feature_id, 1])),
      }),
    );
    const result = await harness.call("map_changes", { target_id: IDS.target, paths: ["a.py"] });
    expect(result.isError, result.text.slice(0, 300)).toBe(false);
    expect(result.body.features).toHaveLength(25);
    expect(result.body.features_total).toBe(40);
    expect(result.body.features[0]).toMatchObject({ matched_paths_total: 10 });
    expect(result.body.features[0].matched_paths).toHaveLength(6);
    expect(result.body.unmapped_paths).toHaveLength(50);
    expect(result.body.unmapped_paths_total).toBe(80);
    expect(result.body.feature_ids).toHaveLength(40);
    expect(Object.keys(result.body.scenario_count_by_feature)).toHaveLength(40);
    expect(result.body.lists_truncated).toBe(true);
  });

  it("shortens a very long path in the lists", async () => {
    answerWith(impactFixture({ unmapped_paths: ["u".repeat(400)] }));
    const result = await harness.call("map_changes", { target_id: IDS.target, paths: ["a.py"] });
    expect(result.body.unmapped_paths[0]).toBe(`${"u".repeat(160)}...`);
  });

  it.each([
    ["not_found", 404],
    ["forbidden", 403],
  ])("passes the API error %s on", async (code, status) => {
    mswServer.use(
      http.post(`${API}/targets/:targetId/impact`, () => HttpResponse.json(errorBody(code, "Refused"), { status })),
    );
    const result = await harness.call("map_changes", { target_id: IDS.target, paths: ["a.py"] });
    expect(result.isError).toBe(true);
    expect(result.body.error).toMatchObject({ code, status });
  });

  it("sends no idempotency key, because it changes nothing", async () => {
    await harness.call("map_changes", { target_id: IDS.target, paths: ["a.py"] });
    const [request] = requestsTo("POST", IMPACT_PATH);
    expect(request?.headers["idempotency-key"]).toBeUndefined();
  });
});
