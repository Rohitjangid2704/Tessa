import { HttpResponse, http } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { BASE_URL, IDS, TOKEN, WATCH_GLOBS, bundleWatchFixture, errorBody } from "./fixtures";
import { createHarness, mswServer, requestsTo, resetSeen, type Harness } from "./harness";

const API = `${BASE_URL}/api/v1`;

let harness: Harness;

beforeAll(() => mswServer.listen({ onUnhandledRequest: "error" }));
afterAll(() => mswServer.close());
afterEach(() => mswServer.resetHandlers());

beforeEach(() => {
  resetSeen();
  harness = createHarness();
});

describe("bundle_watch", () => {
  it("returns the commit, the globs and the same globs as git pathspecs", async () => {
    const result = await harness.call("bundle_watch", { target_id: IDS.target });
    expect(result.isError).toBe(false);
    expect(result.body).toMatchObject({
      target_id: IDS.target,
      has_bundle: true,
      bundle_id: IDS.bundle,
      bundle_version: 4,
      source_commit: bundleWatchFixture.source_commit,
      source_branch: "main",
      source_dirty: false,
      watch_globs: [...WATCH_GLOBS, "backend/rooms/**"],
      manifest_globs: ["backend/rooms/**"],
      watch_globs_total: 5,
      watch_globs_truncated: false,
    });
    expect(result.body.git_pathspecs).toEqual([...WATCH_GLOBS, "backend/rooms/**"].map((glob) => `:(glob)${glob}`));
    expect(requestsTo("GET", `/targets/${IDS.target}/bundle/watch`)).toHaveLength(1);
  });

  it("uses the target of the session when none is passed", async () => {
    harness.session.state.targetId = IDS.target;
    const result = await harness.call("bundle_watch");
    expect(result.isError).toBe(false);
    expect(requestsTo("GET", `/targets/${IDS.target}/bundle/watch`)).toHaveLength(1);
  });

  it("needs a target", async () => {
    const result = await harness.call("bundle_watch");
    expect(result.body.error.code).toBe("target_required");
    expect(requestsTo("GET", `/targets/${IDS.target}/bundle/watch`)).toHaveLength(0);
  });

  it("refuses a target id that is not a uuid before any request", async () => {
    const result = await harness.call("bundle_watch", { target_id: "not-a-uuid" });
    expect(result.body.error.code).toBe("invalid_arguments");
  });

  it("says so when the target has no bundle and when the bundle records no commit", async () => {
    mswServer.use(
      http.get(`${API}/targets/:targetId/bundle/watch`, () =>
        HttpResponse.json({
          ...bundleWatchFixture,
          bundle_id: null,
          bundle_version: null,
          source_commit: null,
          source_branch: null,
          source_dirty: null,
          manifest_globs: [],
          watch_globs: WATCH_GLOBS,
        }),
      ),
    );
    const result = await harness.call("bundle_watch", { target_id: IDS.target });
    expect(result.isError).toBe(false);
    expect(result.body).toMatchObject({ has_bundle: false, bundle_id: null, source_commit: null, manifest_globs: [] });
    expect(result.body.git_pathspecs).toHaveLength(WATCH_GLOBS.length);
  });

  it("cuts a very long list of globs and says so", async () => {
    const globs = Array.from({ length: 260 }, (_, index) => `src/area${index}/**`);
    mswServer.use(
      http.get(`${API}/targets/:targetId/bundle/watch`, () =>
        HttpResponse.json({ ...bundleWatchFixture, watch_globs: globs, manifest_globs: globs }),
      ),
    );
    const result = await harness.call("bundle_watch", { target_id: IDS.target });
    expect(result.body.watch_globs).toHaveLength(200);
    expect(result.body.git_pathspecs).toHaveLength(200);
    expect(result.body.watch_globs_total).toBe(260);
    expect(result.body.watch_globs_truncated).toBe(true);
  });

  it("maps a 404 to an error", async () => {
    mswServer.use(
      http.get(`${API}/targets/:targetId/bundle/watch`, () =>
        HttpResponse.json(errorBody("not_found", "Target not found"), { status: 404 }),
      ),
    );
    const result = await harness.call("bundle_watch", { target_id: IDS.target });
    expect(result.isError).toBe(true);
    expect(result.body.error).toMatchObject({ code: "not_found", status: 404 });
  });

  it("never carries the token in its result", async () => {
    mswServer.use(
      http.get(`${API}/targets/:targetId/bundle/watch`, () =>
        HttpResponse.json({ ...bundleWatchFixture, source_branch: `Bearer ${TOKEN}` }),
      ),
    );
    const result = await harness.call("bundle_watch", { target_id: IDS.target });
    expect(result.text).not.toContain(TOKEN);
  });
});
