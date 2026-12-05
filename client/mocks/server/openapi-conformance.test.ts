import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  Label,
  LabelTaskPage,
  OracleTemplatePage,
  Run,
  RunHandle,
  RunScenarioPage,
  RunSummaryPage,
  Scenario,
  ScenarioVersionPage,
  SeedPage,
  Step,
} from "@/lib/api/types";
import { ORACLE_RESULT_IDS, ORACLE_TEMPLATE_IDS } from "@/mocks/fixtures/oracle-templates";
import { handlers } from "@/mocks/handlers";
import { isTerminal } from "@/mocks/stage2/support";
import type { RunningMockServer } from "@/mocks/server/http";
import { mockState } from "@/mocks/state";
import { startMockApi } from "@/tests/utils/mock-api";
import { createContractValidator, type ContractCheck } from "@/tests/utils/contract";
import {
  createStage2Client,
  FeedProbe,
  GRACIE_ID,
  STAGE_ONE_IDS,
  STAGE_TWO_IDS,
  type Role,
  type Stage2Client,
} from "@/tests/utils/stage2";
import { mintApiToken } from "@/tests/utils/tokens";

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
type Caller = Role | "anonymous";

interface Exchange {
  method: Method;
  template: string;
  params?: Record<string, string>;
  query?: string;
  body?: unknown;
  invalidBody?: boolean | "format";
  as?: Caller;
  headers?: Record<string, string>;
  status: number;
  mediaType?: string;
}

interface Result {
  response: Response;
  json: unknown;
  text: string;
}

vi.setConfig({ testTimeout: 120_000 });

const MISSING_ID = "0198f6f2-4c2a-7d10-9c1e-000000000000";
const SETTLE_WAIT_MS = 450;
const FINISHED_RUN_STATUSES: readonly string[] = [
  "completed",
  "failed",
  "canceled",
  "budget_exceeded",
];

const STAGE_PATH_PATTERNS = [
  /^\/api\/v1\/plans/,
  /^\/api\/v1\/scenarios/,
  /^\/api\/v1\/runs/,
  /^\/api\/v1\/run-scenarios/,
  /^\/api\/v1\/steps/,
  /^\/api\/v1\/artifacts/,
  /^\/api\/v1\/feeds/,
  /^\/api\/v1\/seeds/,
  /^\/api\/v1\/targets\/\{target_id\}\/seeds/,
  /^\/api\/v1\/oracle-/,
  /^\/api\/v1\/probes/,
  /^\/api\/v1\/settings/,
  /^\/api\/v1\/labels/,
];

const SKIPPED_OPERATIONS: Readonly<Record<string, string>> = {
  "GET /api/v1/runs/{run_id}/evidence-pack":
    "the web app links to the evidence pack and never fetches it, so the mock API does not serve it",
  "GET /api/v1/runs/{run_id}/evidence-pack.html":
    "the web app links to the printable page and never fetches it, so the mock API does not serve it",
  "POST /api/v1/scenarios/{scenario_id}/repair":
    "only the plugin records a repair; no screen of the web app calls it",
};

const ROUTE_ALIASES: Readonly<Record<string, string>> = {
  "GET /schemas/{file}": "GET /schemas/{name}.v{version}.json",
  "GET /api/v1/bundles/{bundle_id}/files/*": "GET /api/v1/bundles/{bundle_id}/files/{path}",
};

const contract = createContractValidator();
const covered = new Set<string>();

let running: RunningMockServer;
let client: Stage2Client;

beforeAll(async () => {
  running = await startMockApi();
  client = createStage2Client(running.baseUrl);
});

afterAll(async () => {
  mockState.reset();
  await running.close();
});

beforeEach(async () => {
  mockState.reset();
  await client.control.clock({ speed: 1000 });
});

function servedRoutes(): string[] {
  return handlers.flatMap((handler) => {
    const { method, path } = handler.info;
    if (typeof path !== "string" || path.startsWith("*/__mock/")) {
      return [];
    }
    const template = path.replace(/^\*/, "").replace(/:(\w+)/g, "{$1}");
    const label = `${String(method).toUpperCase()} ${template}`;
    return [ROUTE_ALIASES[label] ?? label];
  });
}

function fill(template: string, params: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (_match, name: string) => {
    const value = params[name];
    if (value === undefined) {
      throw new Error(`no value for {${name}} in ${template}`);
    }
    return encodeURIComponent(value);
  });
}

function expectConforming(check: ContractCheck, label: string): void {
  expect(check.errors, label).toEqual([]);
  expect(check.valid, label).toBe(true);
}

async function exchange(spec: Exchange): Promise<Result> {
  const label = `${spec.method} ${spec.template}`;
  const path = fill(spec.template, spec.params ?? {});
  if (spec.body !== undefined) {
    const request = contract.checkRequestBody(spec.method, spec.template, spec.body);
    if (spec.invalidBody === "format") {
      expect(request.valid, `${label} format-only fixture: ${JSON.stringify(spec.body)}`).toBe(
        true,
      );
    } else if (spec.invalidBody === true) {
      expect(
        request.valid,
        `${label} fixture must break the request schema: ${JSON.stringify(spec.body)}`,
      ).toBe(false);
    } else {
      expectConforming(request, `${label} request body ${JSON.stringify(spec.body)}`);
    }
  }
  const caller = spec.as ?? "admin";
  const authorization = caller === "anonymous" ? {} : await client.headers(caller);
  const response = await fetch(`${running.baseUrl}${path}${spec.query ? `?${spec.query}` : ""}`, {
    method: spec.method,
    headers: {
      ...authorization,
      ...(spec.body === undefined ? {} : { "Content-Type": "application/json" }),
      ...spec.headers,
    },
    body: spec.body === undefined ? undefined : JSON.stringify(spec.body),
  });
  const text = await response.text();
  expect(response.status, `${label} answered ${response.status}: ${text.slice(0, 300)}`).toBe(
    spec.status,
  );
  expect(
    contract.responseStatuses(spec.method, spec.template),
    `${label} must declare a ${spec.status} response`,
  ).toContain(String(spec.status));
  covered.add(label);
  if (spec.status === 204) {
    expect(text, `${label} 204 body`).toBe("");
    return { response, json: null, text };
  }
  if (spec.mediaType !== undefined) {
    expect(response.headers.get("content-type") ?? "", `${label} content type`).toContain(
      spec.mediaType,
    );
    expectConforming(
      contract.checkResponse(spec.method, spec.template, spec.status, text, spec.mediaType),
      `${label} ${spec.status} response`,
    );
    return { response, json: null, text };
  }
  const json: unknown = JSON.parse(text);
  expectConforming(
    contract.checkResponse(spec.method, spec.template, spec.status, json),
    `${label} ${spec.status} response`,
  );
  return { response, json, text };
}

function seededStep(name: string): string {
  const id = STAGE_TWO_IDS.steps[name];
  if (id === undefined) {
    throw new Error(`no seeded step ${name}`);
  }
  return id;
}

function key(): Record<string, string> {
  return { "Idempotency-Key": crypto.randomUUID() };
}

async function settleAll(): Promise<void> {
  await client.control.settle();
}

describe("Stage 2: plans", () => {
  it("previews, creates, lists, reads, updates and deletes a plan", async () => {
    const body = client.planBody({ saved: true, name: "Conformance plan" });
    await exchange({ method: "POST", template: "/api/v1/plans/preview", body, status: 200 });
    await exchange({
      method: "POST",
      template: "/api/v1/plans/preview",
      body: client.planBody({ selection: { feature_ids: [], area_ids: [], roles: [] } }),
      status: 200,
    });
    const created = await exchange({
      method: "POST",
      template: "/api/v1/plans",
      body,
      headers: key(),
      status: 201,
    });
    const plan = created.json as { id: string };
    await exchange({
      method: "GET",
      template: "/api/v1/plans",
      query: `target_id=${GRACIE_ID}&saved=true&limit=2&include_total=true&sort=-created_at`,
      status: 200,
    });
    await exchange({ method: "GET", template: "/api/v1/plans", status: 200 });
    for (const id of Object.values(STAGE_TWO_IDS.plans).concat(plan.id)) {
      await exchange({
        method: "GET",
        template: "/api/v1/plans/{plan_id}",
        params: { plan_id: id },
        status: 200,
      });
      await exchange({
        method: "GET",
        template: "/api/v1/plans/{plan_id}/cells",
        params: { plan_id: id },
        query: "limit=5&include_total=true",
        status: 200,
      });
    }
    await exchange({
      method: "GET",
      template: "/api/v1/plans/{plan_id}/cells",
      params: { plan_id: STAGE_TWO_IDS.plans.smartLog },
      query:
        "status=empty&status=generated&feature_id=smart_log.read.open_maintenance&sort=-status",
      status: 200,
    });
    await exchange({
      method: "PATCH",
      template: "/api/v1/plans/{plan_id}",
      params: { plan_id: plan.id },
      body: { name: "Renamed", selection: client.selection({ k: 2 }) },
      status: 200,
    });
    await exchange({
      method: "PATCH",
      template: "/api/v1/plans/{plan_id}",
      params: { plan_id: plan.id },
      body: { name: null },
      status: 200,
    });
    await exchange({
      method: "DELETE",
      template: "/api/v1/plans/{plan_id}",
      params: { plan_id: plan.id },
      status: 204,
    });
  });

  it("answers the declared errors with an ErrorResponse", async () => {
    const plan = { plan_id: STAGE_TWO_IDS.plans.smartLog };
    await exchange({
      method: "GET",
      template: "/api/v1/plans/{plan_id}",
      params: { plan_id: MISSING_ID },
      status: 404,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/plans/{plan_id}",
      params: { plan_id: "not-a-uuid" },
      status: 422,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/plans/{plan_id}",
      params: plan,
      as: "anonymous",
      status: 401,
    });
    await exchange({
      method: "DELETE",
      template: "/api/v1/plans/{plan_id}",
      params: plan,
      as: "viewer",
      status: 403,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/plans",
      query: "unknown=1",
      status: 422,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/plans/preview",
      body: client.planBody({ target_id: MISSING_ID }),
      status: 404,
    });
  });

  it("rejects the bodies the request schema rejects", async () => {
    const valid = client.planBody();
    await exchange({
      method: "POST",
      template: "/api/v1/plans/preview",
      body: { ...valid, target_id: "not-a-uuid" },
      invalidBody: "format",
      status: 422,
    });
    const invalidBodies: unknown[] = [
      { ...valid, saved: "yes" },
      { target_id: GRACIE_ID, saved: false },
      { ...valid, selection: { ...valid.selection, k: 11 } },
      { ...valid, selection: { ...valid.selection, k: 0 } },
      { ...valid, selection: { ...valid.selection, interface_mode: "sideways" } },
      { ...valid, selection: { ...valid.selection, depth: "exhaustive" } },
      { ...valid, selection: { ...valid.selection, feature_ids: "x" } },
      { ...valid, selection: { ...valid.selection, budget: { max_usd: -1, max_minutes: 0 } } },
      { ...valid, name: "" },
    ];
    for (const body of invalidBodies) {
      await exchange({
        method: "POST",
        template: "/api/v1/plans/preview",
        body,
        invalidBody: true,
        status: 422,
      });
    }
    for (const body of [{ name: "" }, { name: 3 }, { selection: { k: 1 } }]) {
      await exchange({
        method: "PATCH",
        template: "/api/v1/plans/{plan_id}",
        params: { plan_id: STAGE_TWO_IDS.plans.smartLog },
        body,
        invalidBody: true,
        status: 422,
      });
    }
  });
});

describe("Stage 2: scenarios", () => {
  it("lists and reads every kind of scenario", async () => {
    const page = (
      await exchange({
        method: "GET",
        template: "/api/v1/scenarios",
        query: `target_id=${GRACIE_ID}&include_synthetic=true&limit=200&include_total=true`,
        status: 200,
      })
    ).json as { items: Array<{ id: string }> };
    expect(page.items.length).toBeGreaterThan(60);
    for (const query of [
      "status=invalid",
      "status=accepted&status=in_review&origin=authored&origin=generated",
      "family=smart-log&feature_id=smart_log.read.open_maintenance",
      "q=login&sort=-updated_at",
      `plan_id=${STAGE_TWO_IDS.plans.smartLog}`,
      "include_synthetic=false&limit=3&sort=title",
    ]) {
      await exchange({ method: "GET", template: "/api/v1/scenarios", query, status: 200 });
    }
    for (const item of page.items) {
      await exchange({
        method: "GET",
        template: "/api/v1/scenarios/{scenario_id}",
        params: { scenario_id: item.id },
        status: 200,
      });
    }
    await exchange({
      method: "GET",
      template: "/api/v1/scenarios/{scenario_id}",
      params: { scenario_id: MISSING_ID },
      status: 404,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/scenarios",
      query: "origin=nonsense",
      status: 422,
    });
  });
});

describe("Stage 2: runs, run scenarios and steps of the seeded history", () => {
  it("reads every seeded run down to its steps and events", async () => {
    await client.control.productionTarget();
    const list = (
      await exchange({
        method: "GET",
        template: "/api/v1/runs",
        query: `target_id=${GRACIE_ID}&limit=50&include_total=true`,
        status: 200,
      })
    ).json as RunSummaryPage;
    expect(list.items.length).toBeGreaterThanOrEqual(6);
    for (const query of [
      "status=completed&status=failed&kind=suite",
      `plan_id=${STAGE_TWO_IDS.plans.smartLog}`,
      "created_after=2020-01-01T00:00:00Z&created_before=2099-01-01T00:00:00Z&sort=-created_at",
    ]) {
      await exchange({ method: "GET", template: "/api/v1/runs", query, status: 200 });
    }
    const stepIds = new Set<string>();
    for (const runId of Object.values(STAGE_TWO_IDS.runs)) {
      const run = (
        await exchange({
          method: "GET",
          template: "/api/v1/runs/{run_id}",
          params: { run_id: runId },
          status: 200,
        })
      ).json as Run;
      expect(run.id).toBe(runId);
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/gate",
        params: { run_id: runId },
        status: isTerminal(run.status) ? 200 : 409,
      });
      const scenarios = (
        await exchange({
          method: "GET",
          template: "/api/v1/runs/{run_id}/scenarios",
          params: { run_id: runId },
          query: "limit=200&include_total=true",
          status: 200,
        })
      ).json as RunScenarioPage;
      for (const scenario of scenarios.items) {
        const detail = (
          await exchange({
            method: "GET",
            template: "/api/v1/run-scenarios/{run_scenario_id}",
            params: { run_scenario_id: scenario.id },
            status: 200,
          })
        ).json as { steps: Array<{ id: string }> };
        for (const step of detail.steps) {
          stepIds.add(step.id);
        }
      }
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/browser-sessions",
        params: { run_id: runId },
        status: 200,
      });
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/browser-sessions",
        params: { run_id: runId },
        query: "status=ended&status=active",
        status: 200,
      });
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/stats",
        params: { run_id: runId },
        status: 200,
      });
      for (const query of [
        "limit=200&include_total=true",
        "limit=2&sort=-status",
        "status=fail&status=flaky&status=uncertain&pack=generic&pack=llm_app&pack=target",
        "invariant_id=auth_boundaries&sort=created_at",
      ]) {
        await exchange({
          method: "GET",
          template: "/api/v1/runs/{run_id}/invariants",
          params: { run_id: runId },
          query,
          status: 200,
        });
      }
      const finished = FINISHED_RUN_STATUSES.includes(run.status);
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/report",
        params: { run_id: runId },
        status: finished ? 200 : 409,
      });
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/report.html",
        params: { run_id: runId },
        status: finished ? 200 : 409,
        mediaType: finished ? "text/html" : undefined,
      });
      const events = (await client.getEvents(runId)) as Array<Record<string, unknown>>;
      for (const event of events) {
        expectConforming(
          contract.checkSchema("StreamEvent", event),
          `${runId} event ${String(event.type)}#${String(event.seq)}`,
        );
      }
    }
    for (const stepId of [...stepIds, ...Object.values(STAGE_TWO_IDS.steps)]) {
      await exchange({
        method: "GET",
        template: "/api/v1/steps/{step_id}",
        params: { step_id: stepId },
        status: 200,
      });
    }
    expect(stepIds.size).toBeGreaterThan(100);
  });

  it("diffs a run against an earlier one", async () => {
    const { completed, previousCompleted, failed } = STAGE_TWO_IDS.runs;
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/diff",
      params: { run_id: completed },
      status: 200,
    });
    for (const [runId, against] of [
      [completed, previousCompleted],
      [failed, completed],
      [completed, completed],
    ] as const) {
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/diff",
        params: { run_id: runId },
        query: `against=${against}`,
        status: 200,
      });
    }
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/diff",
      params: { run_id: previousCompleted },
      status: 404,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/diff",
      params: { run_id: completed },
      query: `against=${MISSING_ID}`,
      status: 404,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/diff",
      params: { run_id: completed },
      query: "against=nope",
      status: 422,
    });
  });

  it("filters run scenarios and pages the event log", async () => {
    const runId = STAGE_TWO_IDS.runs.flaky;
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/scenarios",
      params: { run_id: runId },
      query:
        "status=finished&status=skipped&verdict=pass&verdict=flaky&family=smart-log&role=guest&sort=-status,role",
      status: 200,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/events",
      params: { run_id: runId },
      query: "after_seq=3&limit=5&order=asc&type=scenario.queued",
      status: 200,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/events",
      params: { run_id: runId },
      query: "before_seq=40&limit=5&order=desc",
      status: 200,
    });
  });

  it("answers the declared errors for runs, run scenarios and steps", async () => {
    for (const [template, name] of [
      ["/api/v1/runs/{run_id}", "run_id"],
      ["/api/v1/runs/{run_id}/scenarios", "run_id"],
      ["/api/v1/runs/{run_id}/browser-sessions", "run_id"],
      ["/api/v1/runs/{run_id}/stats", "run_id"],
      ["/api/v1/runs/{run_id}/invariants", "run_id"],
      ["/api/v1/runs/{run_id}/diff", "run_id"],
      ["/api/v1/runs/{run_id}/report", "run_id"],
      ["/api/v1/runs/{run_id}/report.html", "run_id"],
      ["/api/v1/run-scenarios/{run_scenario_id}", "run_scenario_id"],
      ["/api/v1/steps/{step_id}", "step_id"],
    ] as const) {
      await exchange({ method: "GET", template, params: { [name]: MISSING_ID }, status: 404 });
      await exchange({ method: "GET", template, params: { [name]: "nope" }, status: 422 });
      await exchange({
        method: "GET",
        template,
        params: { [name]: MISSING_ID },
        as: "anonymous",
        status: 401,
      });
    }
    await exchange({
      method: "GET",
      template: "/api/v1/runs",
      query: "status=teleporting",
      status: 422,
    });
    await exchange({ method: "GET", template: "/api/v1/runs", query: "bogus=1", status: 422 });
    await exchange({
      method: "GET",
      template: "/api/v1/runs",
      query: `run_group_id=${MISSING_ID}`,
      status: 422,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/invariants",
      params: { run_id: STAGE_TWO_IDS.runs.completed },
      query: "pack=nonsense",
      status: 422,
    });
  });
});

describe("Stage 2: starting and canceling runs", () => {
  it("starts a run from a saved plan and from an inline plan, then reads it live and finished", async () => {
    await client.control.hold("first_step");
    const fromPlan = (
      await exchange({
        method: "POST",
        template: "/api/v1/runs",
        body: { plan_id: STAGE_TWO_IDS.plans.guestFlows, max_concurrency: 2, reset_seed: false },
        headers: key(),
        status: 202,
      })
    ).json as { run_id: string };
    const inline = (
      await exchange({
        method: "POST",
        template: "/api/v1/runs",
        body: {
          plan: client.planBody({
            selection: {
              feature_ids: ["guest_requests.flow.request_and_track"],
              roles: ["guest"],
              interface_mode: "browser_only",
            },
          }),
        },
        headers: key(),
        status: 202,
      })
    ).json as { run_id: string };
    await new Promise((resolve) => setTimeout(resolve, SETTLE_WAIT_MS));
    for (const runId of [fromPlan.run_id, inline.run_id]) {
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}",
        params: { run_id: runId },
        status: 200,
      });
      const scenarios = (
        await exchange({
          method: "GET",
          template: "/api/v1/runs/{run_id}/scenarios",
          params: { run_id: runId },
          status: 200,
        })
      ).json as RunScenarioPage;
      for (const scenario of scenarios.items) {
        await exchange({
          method: "GET",
          template: "/api/v1/run-scenarios/{run_scenario_id}",
          params: { run_scenario_id: scenario.id },
          status: 200,
        });
      }
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/browser-sessions",
        params: { run_id: runId },
        status: 200,
      });
      for (const template of [
        "/api/v1/runs/{run_id}/stats",
        "/api/v1/runs/{run_id}/invariants",
      ] as const) {
        await exchange({ method: "GET", template, params: { run_id: runId }, status: 200 });
      }
      for (const template of [
        "/api/v1/runs/{run_id}/report",
        "/api/v1/runs/{run_id}/report.html",
      ] as const) {
        await exchange({ method: "GET", template, params: { run_id: runId }, status: 409 });
      }
    }
    const canceled = await exchange({
      method: "POST",
      template: "/api/v1/runs/{run_id}/cancel",
      params: { run_id: fromPlan.run_id },
      status: 202,
    });
    expect((canceled.json as Run).status).toBe("canceling");
    await exchange({
      method: "POST",
      template: "/api/v1/runs/{run_id}/cancel",
      params: { run_id: fromPlan.run_id },
      as: "viewer",
      status: 403,
    });
    await client.control.release();
    await settleAll();
    for (const runId of [fromPlan.run_id, inline.run_id]) {
      const run = (
        await exchange({
          method: "GET",
          template: "/api/v1/runs/{run_id}",
          params: { run_id: runId },
          status: 200,
        })
      ).json as Run;
      expect(["canceled", "completed"]).toContain(run.status);
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/report",
        params: { run_id: runId },
        status: 200,
      });
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/stats",
        params: { run_id: runId },
        status: 200,
      });
      const events = (await client.getEvents(runId)) as Array<Record<string, unknown>>;
      for (const event of events) {
        expectConforming(
          contract.checkSchema("StreamEvent", event),
          `${runId} event ${String(event.type)}#${String(event.seq)}`,
        );
      }
    }
    await exchange({
      method: "POST",
      template: "/api/v1/runs/{run_id}/cancel",
      params: { run_id: inline.run_id },
      status: 409,
    });
  });

  it("answers the declared errors when a run cannot start", async () => {
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: { plan_id: STAGE_TWO_IDS.plans.smartLog },
      status: 400,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: { plan_id: MISSING_ID },
      headers: key(),
      status: 404,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: { plan_id: STAGE_TWO_IDS.plans.smartLog },
      headers: key(),
      as: "viewer",
      status: 403,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: { plan_id: STAGE_TWO_IDS.plans.smartLog },
      as: "anonymous",
      headers: key(),
      status: 401,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: {},
      headers: key(),
      status: 422,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: { plan_id: STAGE_TWO_IDS.plans.smartLog },
      headers: { "Idempotency-Key": "reused-key-0001" },
      status: 202,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: { plan_id: STAGE_TWO_IDS.plans.apiSweep },
      headers: { "Idempotency-Key": "reused-key-0001" },
      status: 409,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: { plan_id: "not-a-uuid" },
      invalidBody: "format",
      headers: key(),
      status: 422,
    });
    const invalidBodies: unknown[] = [
      { plan_id: STAGE_TWO_IDS.plans.smartLog, max_concurrency: 0 },
      { plan_id: STAGE_TWO_IDS.plans.smartLog, reset_seed: "yes" },
      { plan: { target_id: GRACIE_ID } },
    ];
    for (const body of invalidBodies) {
      await exchange({
        method: "POST",
        template: "/api/v1/runs",
        body,
        invalidBody: true,
        headers: key(),
        status: 422,
      });
    }
  });
});

describe("Stage 2: artifacts, feed and socket", () => {
  it("serves artifact bytes, ranges and the declared errors", async () => {
    const step = (
      await exchange({
        method: "GET",
        template: "/api/v1/steps/{step_id}",
        params: { step_id: seededStep("browserClick") },
        status: 200,
      })
    ).json as Step;
    expect(step.artifacts.length).toBeGreaterThanOrEqual(3);
    const declared = new Set(
      Object.keys(
        contract.operation("GET", "/api/v1/artifacts/{token}").responses["200"]?.content ?? {},
      ),
    );
    for (const artifact of step.artifacts) {
      expect(artifact.url.startsWith("/api/v1/artifacts/")).toBe(true);
      const response = await fetch(new URL(artifact.url, running.baseUrl));
      expect(response.status).toBe(200);
      expect(declared.has(response.headers.get("content-type") ?? "")).toBe(true);
      expect((await response.arrayBuffer()).byteLength).toBe(artifact.size_bytes);
      const partial = await fetch(new URL(artifact.url, running.baseUrl), {
        headers: { Range: "bytes=0-9" },
      });
      expect(partial.status).toBe(206);
      expect(partial.headers.get("content-range")).toBe(`bytes 0-9/${artifact.size_bytes}`);
      expect(declared.has(partial.headers.get("content-type") ?? "")).toBe(true);
      const beyond = await fetch(new URL(artifact.url, running.baseUrl), {
        headers: { Range: `bytes=${artifact.size_bytes + 10}-` },
      });
      expect(beyond.status).toBe(416);
      expectConforming(
        contract.checkResponse("GET", "/api/v1/artifacts/{token}", 416, await beyond.json()),
        "416 response",
      );
    }
    const first = step.artifacts[0];
    const token = first?.url.slice("/api/v1/artifacts/".length) ?? "";
    await exchange({
      method: "GET",
      template: "/api/v1/artifacts/{token}",
      params: { token: `${token}tampered` },
      as: "anonymous",
      status: 403,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/artifacts/{token}",
      params: { token: "garbage" },
      as: "anonymous",
      status: 403,
    });
  });

  it("streams run events on the feed in the StreamEvent shape", async () => {
    const feed = await client.openFeed(`target_id=${GRACIE_ID}&kind=suite`);
    expect(feed.status).toBe(200);
    expect(feed.contentType).toContain("text/event-stream");
    expect(
      Object.keys(contract.operation("GET", "/api/v1/feeds/runs").responses["200"]?.content ?? {}),
    ).toContain("text/event-stream");
    await feed.waitForType("stream.hello");
    const handle = await client.startInlineRun({
      feature_ids: ["smart_log.read.open_maintenance"],
    });
    await client.control.settle();
    await feed.waitForType("run.finished");
    expect(feed.messages.length).toBeGreaterThan(5);
    for (const message of feed.messages) {
      expectConforming(
        contract.checkSchema("StreamEvent", message.envelope),
        `feed ${message.envelope.type}`,
      );
    }
    expect(feed.types).toEqual(expect.arrayContaining(["run.created", "run.finished"]));
    expect(handle.run_id).toBeTruthy();
    feed.close();
    await exchange({
      method: "GET",
      template: "/api/v1/feeds/runs",
      as: "anonymous",
      status: 401,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/feeds/runs",
      query: "bogus=1",
      status: 422,
    });
  });

  it("sends only StreamEvent frames, tile frames included, on the run socket", async () => {
    await client.control.clock({ speed: 6 });
    await client.control.hold("first_step");
    const handle = await client.startInlineRun({
      feature_ids: ["guest_requests.flow.request_and_track"],
      roles: ["guest"],
      interface_mode: "browser_only",
    });
    const socket = await client.openRunSocket(handle.run_id);
    await socket.waitForType("stream.replay_end");
    await client.control.release();
    await socket.waitForType("tile.frame", 8000);
    await socket.waitForType("run.finished", 20000);
    expect(socket.types).toEqual(expect.arrayContaining(["stream.hello", "tile.frame"]));
    for (const frame of socket.frames) {
      expectConforming(contract.checkSchema("StreamEvent", frame), `socket ${frame.type}`);
    }
    socket.close();
  });
});

describe("Stage 3: oracle", () => {
  it("lists and reads every template and result", async () => {
    const list = (
      await exchange({
        method: "GET",
        template: "/api/v1/oracle-templates",
        query: `target_id=${GRACIE_ID}&limit=50&include_total=true`,
        status: 200,
      })
    ).json as OracleTemplatePage;
    expect(list.items.length).toBe(Object.keys(ORACLE_TEMPLATE_IDS).length);
    for (const query of [
      "feature_id=smart_log.read.open_maintenance",
      "feature_id=smart_log.read.open_maintenance&feature_id=smart_log.read.issue_detail",
      "approval=approved&approval=unreviewed&sort=name",
      `bundle_id=${list.items[0]?.bundle_id}`,
    ]) {
      await exchange({ method: "GET", template: "/api/v1/oracle-templates", query, status: 200 });
    }
    for (const id of Object.values(ORACLE_TEMPLATE_IDS)) {
      await exchange({
        method: "GET",
        template: "/api/v1/oracle-templates/{oracle_template_id}",
        params: { oracle_template_id: id },
        status: 200,
      });
      await exchange({
        method: "GET",
        template: "/api/v1/oracle-templates/{oracle_template_id}/results",
        params: { oracle_template_id: id },
        query: "limit=3&include_total=true",
        status: 200,
      });
    }
    for (const id of Object.values(ORACLE_RESULT_IDS)) {
      await exchange({
        method: "GET",
        template: "/api/v1/oracle-results/{oracle_result_id}",
        params: { oracle_result_id: id },
        status: 200,
      });
    }
  });

  it("runs a template, polls its result and approves it", async () => {
    const params = { tenant_id: "gracie-demo", as_of: "2026-10-01", role: "front_desk" };
    const started = (
      await exchange({
        method: "POST",
        template: "/api/v1/oracle-templates/{oracle_template_id}/runs",
        params: { oracle_template_id: ORACLE_TEMPLATE_IDS.openMaintenance },
        body: { params },
        headers: key(),
        as: "member",
        status: 202,
      })
    ).json as { id: string; status: string };
    expect(started.status).toBe("pending");
    await exchange({
      method: "GET",
      template: "/api/v1/oracle-results/{oracle_result_id}",
      params: { oracle_result_id: started.id },
      status: 200,
    });
    await new Promise((resolve) => setTimeout(resolve, SETTLE_WAIT_MS));
    const settled = (
      await exchange({
        method: "GET",
        template: "/api/v1/oracle-results/{oracle_result_id}",
        params: { oracle_result_id: started.id },
        status: 200,
      })
    ).json as { status: string };
    expect(settled.status).toBe("ok");
    await exchange({
      method: "PUT",
      template: "/api/v1/oracle-templates/{oracle_template_id}/approval",
      params: { oracle_template_id: ORACLE_TEMPLATE_IDS.openMaintenance },
      body: { approved: true, oracle_result_id: started.id },
      as: "member",
      status: 200,
    });
    await exchange({
      method: "PUT",
      template: "/api/v1/oracle-templates/{oracle_template_id}/approval",
      params: { oracle_template_id: ORACLE_TEMPLATE_IDS.openMaintenance },
      body: { approved: false, oracle_result_id: started.id },
      as: "member",
      status: 200,
    });
    await client.control.faults({ oracle_error: true });
    const failing = (
      await exchange({
        method: "POST",
        template: "/api/v1/oracle-templates/{oracle_template_id}/runs",
        params: { oracle_template_id: ORACLE_TEMPLATE_IDS.openMaintenance },
        body: { params },
        headers: key(),
        status: 202,
      })
    ).json as { id: string };
    await new Promise((resolve) => setTimeout(resolve, SETTLE_WAIT_MS));
    const errored = (
      await exchange({
        method: "GET",
        template: "/api/v1/oracle-results/{oracle_result_id}",
        params: { oracle_result_id: failing.id },
        status: 200,
      })
    ).json as { status: string; error: string | null };
    expect(errored.status).toBe("error");
    expect(errored.error).not.toBeNull();
  });

  it("answers the declared errors", async () => {
    const template = { oracle_template_id: ORACLE_TEMPLATE_IDS.openMaintenance };
    const params = { tenant_id: "gracie-demo", as_of: "2026-10-01", role: "front_desk" };
    await exchange({
      method: "GET",
      template: "/api/v1/oracle-templates/{oracle_template_id}",
      params: { oracle_template_id: MISSING_ID },
      status: 404,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/oracle-results/{oracle_result_id}",
      params: { oracle_result_id: MISSING_ID },
      status: 404,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/oracle-templates",
      query: "approval=maybe",
      status: 422,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/oracle-templates/{oracle_template_id}/runs",
      params: template,
      body: { params },
      status: 400,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/oracle-templates/{oracle_template_id}/runs",
      params: template,
      body: { params },
      headers: key(),
      as: "viewer",
      status: 403,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/oracle-templates/{oracle_template_id}/runs",
      params: template,
      body: { params: { tenant_id: "gracie-demo" } },
      headers: key(),
      status: 422,
    });
    for (const body of [{}, { params: "x" }, { params: [] }]) {
      await exchange({
        method: "POST",
        template: "/api/v1/oracle-templates/{oracle_template_id}/runs",
        params: template,
        body,
        invalidBody: true,
        headers: key(),
        status: 422,
      });
    }
    await exchange({
      method: "PUT",
      template: "/api/v1/oracle-templates/{oracle_template_id}/approval",
      params: template,
      body: { approved: true, oracle_result_id: "x" },
      invalidBody: "format",
      as: "member",
      status: 422,
    });
    for (const body of [
      {},
      { approved: "yes", oracle_result_id: ORACLE_RESULT_IDS.openMaintenanceOk },
    ]) {
      await exchange({
        method: "PUT",
        template: "/api/v1/oracle-templates/{oracle_template_id}/approval",
        params: template,
        body,
        invalidBody: true,
        as: "member",
        status: 422,
      });
    }
    const unverifiedRun = (
      await exchange({
        method: "POST",
        template: "/api/v1/oracle-templates/{oracle_template_id}/runs",
        params: { oracle_template_id: ORACLE_TEMPLATE_IDS.rawSqlProbe },
        body: { params: { tenant_id: "gracie-demo" } },
        headers: key(),
        status: 202,
      })
    ).json as { id: string };
    await new Promise((resolve) => setTimeout(resolve, SETTLE_WAIT_MS));
    await exchange({
      method: "PUT",
      template: "/api/v1/oracle-templates/{oracle_template_id}/approval",
      params: { oracle_template_id: ORACLE_TEMPLATE_IDS.rawSqlProbe },
      body: { approved: true, oracle_result_id: unverifiedRun.id },
      as: "member",
      status: 409,
    });
    await exchange({
      method: "PUT",
      template: "/api/v1/oracle-templates/{oracle_template_id}/approval",
      params: template,
      body: { approved: true, oracle_result_id: MISSING_ID },
      as: "member",
      status: 422,
    });
    await exchange({
      method: "PUT",
      template: "/api/v1/oracle-templates/{oracle_template_id}/approval",
      params: { oracle_template_id: MISSING_ID },
      body: { approved: true, oracle_result_id: ORACLE_RESULT_IDS.openMaintenanceOk },
      as: "member",
      status: 404,
    });
  });
});

describe("Stage 3: seeds", () => {
  const SEED_STATES = [
    "matched",
    "never_reset",
    "mismatch",
    "first_reset",
    "no_reset_script",
    "reset_fails",
  ];

  async function seedState(state: string): Promise<void> {
    const response = await fetch(`${running.baseUrl}/__mock/stage3/seed`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seeds_state: state }),
    });
    expect(response.status).toBe(200);
  }

  async function nameOfGracie(): Promise<string> {
    const target = (await (await client.get(`/api/v1/targets/${GRACIE_ID}`)).json()) as {
      name: string;
    };
    return target.name;
  }

  it("lists and reads the seed versions in every seeded state", async () => {
    for (const state of SEED_STATES) {
      await seedState(state);
      const page = (
        await exchange({
          method: "GET",
          template: "/api/v1/targets/{target_id}/seeds",
          params: { target_id: GRACIE_ID },
          query: "limit=50&include_total=true",
          as: "viewer",
          status: 200,
        })
      ).json as SeedPage;
      expect(page.items.length, state).toBeGreaterThan(0);
      for (const seed of page.items) {
        await exchange({
          method: "GET",
          template: "/api/v1/seeds/{seed_id}",
          params: { seed_id: seed.id },
          as: "viewer",
          status: 200,
        });
      }
    }
    await exchange({
      method: "GET",
      template: "/api/v1/targets/{target_id}/seeds",
      params: { target_id: GRACIE_ID },
      query: "limit=1&sort=version",
      status: 200,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/targets/{target_id}/seeds",
      params: { target_id: STAGE_ONE_IDS.legacyPortal },
      status: 200,
    });
  });

  it("answers the declared errors of the reads", async () => {
    const seeds = { target_id: GRACIE_ID };
    await exchange({
      method: "GET",
      template: "/api/v1/targets/{target_id}/seeds",
      params: { target_id: MISSING_ID },
      status: 404,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/targets/{target_id}/seeds",
      params: { target_id: "nope" },
      status: 422,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/targets/{target_id}/seeds",
      params: seeds,
      query: "bogus=1",
      status: 422,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/targets/{target_id}/seeds",
      params: seeds,
      as: "anonymous",
      status: 401,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/seeds/{seed_id}",
      params: { seed_id: MISSING_ID },
      status: 404,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/seeds/{seed_id}",
      params: { seed_id: "nope" },
      status: 422,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/seeds/{seed_id}",
      params: { seed_id: MISSING_ID },
      as: "anonymous",
      status: 401,
    });
  });

  it("starts a verify run and a reset run for a seed", async () => {
    const seeds = { target_id: GRACIE_ID };
    const name = await nameOfGracie();
    const page = (
      await exchange({
        method: "GET",
        template: "/api/v1/targets/{target_id}/seeds",
        params: seeds,
        status: 200,
      })
    ).json as SeedPage;
    const seedId = page.items[0]?.id;
    expect(seedId).toBeTruthy();
    const verified = (
      await exchange({
        method: "POST",
        template: "/api/v1/targets/{target_id}/seeds/verify",
        params: seeds,
        body: {},
        headers: key(),
        as: "member",
        status: 202,
      })
    ).json as RunHandle;
    expect(verified.kind).toBe("seed");
    await settleAll();
    await exchange({
      method: "POST",
      template: "/api/v1/targets/{target_id}/seeds/verify",
      params: seeds,
      body: { seed_id: seedId },
      headers: key(),
      status: 202,
    });
    await settleAll();
    const reset = (
      await exchange({
        method: "POST",
        template: "/api/v1/targets/{target_id}/seeds/reset",
        params: seeds,
        body: { confirm_target_name: name },
        headers: key(),
        as: "member",
        status: 202,
      })
    ).json as RunHandle;
    expect(reset.kind).toBe("seed");
    await settleAll();
    await exchange({
      method: "POST",
      template: "/api/v1/targets/{target_id}/seeds/reset",
      params: seeds,
      body: { seed_id: seedId, confirm_target_name: name },
      headers: key(),
      status: 202,
    });
    await settleAll();
    for (const runId of [verified.run_id, reset.run_id]) {
      const run = (
        await exchange({
          method: "GET",
          template: "/api/v1/runs/{run_id}",
          params: { run_id: runId },
          status: 200,
        })
      ).json as Run;
      expect(run.kind).toBe("seed");
      const events = (await client.getEvents(runId)) as Array<Record<string, unknown>>;
      for (const event of events) {
        expectConforming(
          contract.checkSchema("StreamEvent", event),
          `${runId} event ${String(event.type)}#${String(event.seq)}`,
        );
      }
    }
  });

  it("answers the declared errors when a seed run cannot start", async () => {
    const seeds = { target_id: GRACIE_ID };
    const name = await nameOfGracie();
    for (const action of ["verify", "reset"] as const) {
      const template = `/api/v1/targets/{target_id}/seeds/${action}` as const;
      const body = action === "reset" ? { confirm_target_name: name } : {};
      await exchange({ method: "POST", template, params: seeds, body, status: 400 });
      await exchange({
        method: "POST",
        template,
        params: seeds,
        body,
        headers: key(),
        as: "viewer",
        status: 403,
      });
      await exchange({
        method: "POST",
        template,
        params: seeds,
        body,
        headers: key(),
        as: "anonymous",
        status: 401,
      });
      await exchange({
        method: "POST",
        template,
        params: { target_id: MISSING_ID },
        body,
        headers: key(),
        status: 404,
      });
      await exchange({
        method: "POST",
        template,
        params: seeds,
        body: { ...body, seed_id: MISSING_ID },
        headers: key(),
        status: 404,
      });
      await exchange({
        method: "POST",
        template,
        params: { target_id: "nope" },
        body,
        headers: key(),
        status: 422,
      });
      await exchange({
        method: "POST",
        template,
        params: seeds,
        body: { ...body, seed_id: "nope" },
        invalidBody: "format",
        headers: key(),
        status: 422,
      });
    }
    await exchange({
      method: "POST",
      template: "/api/v1/targets/{target_id}/seeds/reset",
      params: seeds,
      body: { confirm_target_name: `${name} but not quite` },
      headers: key(),
      status: 422,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/targets/{target_id}/seeds/reset",
      params: seeds,
      body: {},
      invalidBody: true,
      headers: key(),
      status: 422,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/targets/{target_id}/seeds/reset",
      params: seeds,
      body: { confirm_target_name: "n".repeat(121) },
      invalidBody: true,
      headers: key(),
      status: 422,
    });
    await seedState("no_reset_script");
    await exchange({
      method: "POST",
      template: "/api/v1/targets/{target_id}/seeds/reset",
      params: seeds,
      body: { confirm_target_name: name },
      headers: key(),
      status: 409,
    });
    await seedState("matched");
    await client.control.faults({ production_target: true });
    for (const action of ["verify", "reset"] as const) {
      await exchange({
        method: "POST",
        template: `/api/v1/targets/{target_id}/seeds/${action}` as const,
        params: seeds,
        body: action === "reset" ? { confirm_target_name: name } : {},
        headers: key(),
        status: 409,
      });
    }
  });
});

describe("Stage 6: scenario editing", () => {
  const VALID_YAML = [
    "schema_version: 1",
    "title: Staff login rejects a wrong password",
    "family: account-access",
    "role: guest",
    "interface_id: rest_api",
    "steps:",
    "  - adapter: http",
    "    request:",
    "      method: POST",
    "      path: /auth/login",
    "    expect:",
    "      status: 401",
    "",
  ].join("\n");
  const BROKEN_YAML = VALID_YAML.replace("role: guest", "role: nobody\nmystery: 1");

  async function scenarioIds(query: string): Promise<string[]> {
    const page = (
      await exchange({
        method: "GET",
        template: "/api/v1/scenarios",
        query: `target_id=${GRACIE_ID}&include_synthetic=true&limit=200&${query}`,
        status: 200,
      })
    ).json as { items: Array<{ id: string }> };
    return page.items.map((item) => item.id);
  }

  async function firstScenarioWith(status: string): Promise<string> {
    const [id] = await scenarioIds(`status=${status}`);
    if (id === undefined) {
      throw new Error(`no seeded scenario is ${status}`);
    }
    return id;
  }

  it("validates scenario yaml without saving it", async () => {
    for (const yaml of [VALID_YAML, BROKEN_YAML, "title: [unclosed", ""]) {
      const result = (
        await exchange({
          method: "POST",
          template: "/api/v1/scenarios/validate",
          body: { target_id: GRACIE_ID, yaml },
          as: "viewer",
          status: 200,
        })
      ).json as { valid: boolean };
      expect(result.valid, JSON.stringify(yaml)).toBe(yaml === VALID_YAML);
    }
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios/validate",
      body: { target_id: STAGE_ONE_IDS.legacyPortal, yaml: VALID_YAML },
      status: 200,
    });
  });

  it("creates a scenario, saves a new version and reads its history and provenance", async () => {
    const created = (
      await exchange({
        method: "POST",
        template: "/api/v1/scenarios",
        body: { target_id: GRACIE_ID, yaml: VALID_YAML },
        headers: key(),
        as: "member",
        status: 201,
      })
    ).json as Scenario;
    expect(created).toMatchObject({ version: 1, status: "draft", origin: "manual" });
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios",
      body: { target_id: GRACIE_ID, yaml: VALID_YAML.replace("wrong password", "locked account") },
      status: 201,
    });
    const params = { scenario_id: created.id };
    const edited = (
      await exchange({
        method: "PUT",
        template: "/api/v1/scenarios/{scenario_id}",
        params,
        body: { yaml: VALID_YAML.replace("wrong password", "unknown account"), base_version: 1 },
        as: "member",
        status: 200,
      })
    ).json as Scenario;
    expect(edited.version).toBe(2);
    const versions = (
      await exchange({
        method: "GET",
        template: "/api/v1/scenarios/{scenario_id}/versions",
        params,
        query: "limit=1&include_total=true",
        as: "viewer",
        status: 200,
      })
    ).json as ScenarioVersionPage;
    expect(versions.total).toBe(2);
    expect(versions.items).toHaveLength(1);
    await exchange({
      method: "GET",
      template: "/api/v1/scenarios/{scenario_id}/versions",
      params,
      query: "sort=version",
      status: 200,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/scenarios/{scenario_id}/provenance",
      params,
      as: "viewer",
      status: 200,
    });
    await exchange({
      method: "PATCH",
      template: "/api/v1/scenarios/{scenario_id}",
      params,
      body: { status: "accepted" },
      status: 409,
    });
    const retired = (
      await exchange({
        method: "PATCH",
        template: "/api/v1/scenarios/{scenario_id}",
        params,
        body: { status: "retired" },
        as: "member",
        status: 200,
      })
    ).json as Scenario;
    expect(retired.status).toBe("retired");
    await exchange({
      method: "PATCH",
      template: "/api/v1/scenarios/{scenario_id}",
      params,
      body: { status: "quarantined" },
      status: 409,
    });
  });

  it("reads the history and provenance of every kind of scenario", async () => {
    const ids = await scenarioIds("");
    expect(ids.length).toBeGreaterThan(20);
    for (const id of ids) {
      await exchange({
        method: "GET",
        template: "/api/v1/scenarios/{scenario_id}/versions",
        params: { scenario_id: id },
        status: 200,
      });
      await exchange({
        method: "GET",
        template: "/api/v1/scenarios/{scenario_id}/provenance",
        params: { scenario_id: id },
        status: 200,
      });
    }
  });

  it("quarantines and restores an accepted scenario", async () => {
    const params = { scenario_id: await firstScenarioWith("accepted") };
    const quarantined = (
      await exchange({
        method: "PATCH",
        template: "/api/v1/scenarios/{scenario_id}",
        params,
        body: { status: "quarantined" },
        as: "member",
        status: 200,
      })
    ).json as Scenario;
    expect(quarantined.status).toBe("quarantined");
    const restored = (
      await exchange({
        method: "PATCH",
        template: "/api/v1/scenarios/{scenario_id}",
        params,
        body: { status: "accepted" },
        status: 200,
      })
    ).json as Scenario;
    expect(restored.status).toBe("accepted");
  });

  it("accepts and rejects the scenarios of the review queue", async () => {
    const [toAccept, toReject] = await scenarioIds("status=in_review");
    expect(toAccept).toBeDefined();
    expect(toReject).toBeDefined();
    const accepted = (
      await exchange({
        method: "POST",
        template: "/api/v1/scenarios/{scenario_id}/review",
        params: { scenario_id: toAccept ?? "" },
        body: { decision: "accept", note: null },
        as: "member",
        status: 200,
      })
    ).json as Scenario;
    expect(accepted.status).toBe("accepted");
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios/{scenario_id}/review",
      params: { scenario_id: toAccept ?? "" },
      body: { decision: "accept" },
      status: 409,
    });
    const rejected = (
      await exchange({
        method: "POST",
        template: "/api/v1/scenarios/{scenario_id}/review",
        params: { scenario_id: toReject ?? "" },
        body: { decision: "reject", note: "The expected status is wrong" },
        status: 200,
      })
    ).json as Scenario;
    expect(rejected.status).toBe("rejected");
  });

  it("answers the declared errors", async () => {
    const scenario = { scenario_id: await firstScenarioWith("accepted") };
    for (const [method, template, body] of [
      ["GET", "/api/v1/scenarios/{scenario_id}/versions", undefined],
      ["GET", "/api/v1/scenarios/{scenario_id}/provenance", undefined],
      ["PUT", "/api/v1/scenarios/{scenario_id}", { yaml: VALID_YAML, base_version: 1 }],
      ["PATCH", "/api/v1/scenarios/{scenario_id}", { status: "retired" }],
      ["POST", "/api/v1/scenarios/{scenario_id}/review", { decision: "accept" }],
    ] as const) {
      await exchange({ method, template, params: { scenario_id: MISSING_ID }, body, status: 404 });
      await exchange({ method, template, params: { scenario_id: "nope" }, body, status: 422 });
      await exchange({ method, template, params: scenario, body, as: "anonymous", status: 401 });
      if (method !== "GET") {
        await exchange({ method, template, params: scenario, body, as: "viewer", status: 403 });
      }
    }
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios",
      body: { target_id: GRACIE_ID, yaml: VALID_YAML },
      as: "viewer",
      status: 403,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios",
      body: { target_id: GRACIE_ID, yaml: VALID_YAML },
      as: "anonymous",
      status: 401,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios",
      body: { target_id: MISSING_ID, yaml: VALID_YAML },
      status: 404,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios/validate",
      body: { target_id: MISSING_ID, yaml: VALID_YAML },
      status: 404,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios/validate",
      body: { target_id: GRACIE_ID, yaml: VALID_YAML },
      as: "anonymous",
      status: 401,
    });
    await exchange({
      method: "PUT",
      template: "/api/v1/scenarios/{scenario_id}",
      params: scenario,
      body: { yaml: VALID_YAML, base_version: 99 },
      status: 409,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios/{scenario_id}/review",
      params: scenario,
      body: { decision: "accept" },
      status: 409,
    });
    await exchange({
      method: "PATCH",
      template: "/api/v1/scenarios/{scenario_id}",
      params: scenario,
      body: { status: "accepted" },
      status: 409,
    });
  });

  it("rejects the bodies the request schemas reject", async () => {
    const scenario = { scenario_id: await firstScenarioWith("accepted") };
    for (const body of [
      {},
      { target_id: GRACIE_ID },
      { target_id: GRACIE_ID, yaml: "" },
      { target_id: GRACIE_ID, yaml: 5 },
      { yaml: VALID_YAML },
    ]) {
      await exchange({
        method: "POST",
        template: "/api/v1/scenarios",
        body,
        invalidBody: true,
        status: 422,
      });
    }
    await exchange({
      method: "POST",
      template: "/api/v1/scenarios",
      body: { target_id: "nope", yaml: VALID_YAML },
      invalidBody: "format",
      status: 422,
    });
    for (const body of [
      {},
      { target_id: GRACIE_ID },
      { yaml: VALID_YAML },
      { target_id: 5, yaml: "" },
    ]) {
      await exchange({
        method: "POST",
        template: "/api/v1/scenarios/validate",
        body,
        invalidBody: true,
        status: 422,
      });
    }
    for (const body of [
      {},
      { yaml: VALID_YAML },
      { base_version: 1 },
      { yaml: "", base_version: 1 },
      { yaml: VALID_YAML, base_version: 0 },
      { yaml: VALID_YAML, base_version: "1" },
    ]) {
      await exchange({
        method: "PUT",
        template: "/api/v1/scenarios/{scenario_id}",
        params: scenario,
        body,
        invalidBody: true,
        status: 422,
      });
    }
    for (const body of [{}, { status: "draft" }, { status: "" }, { status: null }]) {
      await exchange({
        method: "PATCH",
        template: "/api/v1/scenarios/{scenario_id}",
        params: scenario,
        body,
        invalidBody: true,
        status: 422,
      });
    }
    for (const body of [
      {},
      { decision: "maybe" },
      { decision: "accept", note: "n".repeat(1001) },
      { decision: "accept", note: 5 },
    ]) {
      await exchange({
        method: "POST",
        template: "/api/v1/scenarios/{scenario_id}/review",
        params: scenario,
        body,
        invalidBody: true,
        status: 422,
      });
    }
    await exchange({
      method: "GET",
      template: "/api/v1/scenarios/{scenario_id}/versions",
      params: scenario,
      query: "bogus=1",
      status: 422,
    });
  });
});

describe("Stage 5, 6 and 8: findings, coverage and home feeds", () => {
  async function openFeed(name: string, query = ""): Promise<FeedProbe> {
    const template = `/api/v1/feeds/${name}`;
    const probe = await FeedProbe.open(
      `${running.baseUrl}${template}${query === "" ? "" : `?${query}`}`,
      await mintApiToken(),
    );
    expect(probe.status).toBe(200);
    expect(probe.contentType).toContain("text/event-stream");
    expect(
      Object.keys(contract.operation("GET", template).responses["200"]?.content ?? {}),
    ).toContain("text/event-stream");
    await probe.waitForType("stream.hello");
    return probe;
  }

  function expectStreamEvents(probe: FeedProbe): void {
    expect(probe.messages.length).toBeGreaterThan(1);
    for (const message of probe.messages) {
      expectConforming(
        contract.checkSchema("StreamEvent", message.envelope),
        `feed ${message.envelope.type}`,
      );
    }
  }

  async function emitFinding(action: "created" | "moved" | "occurrence"): Promise<void> {
    const response = await fetch(`${running.baseUrl}/__mock/stage5/emit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    expect(response.status).toBe(200);
  }

  it("streams finding events in the StreamEvent shape", async () => {
    const feed = await openFeed("findings", `target_id=${GRACIE_ID}`);
    await emitFinding("created");
    await emitFinding("moved");
    await emitFinding("occurrence");
    await feed.waitForType("finding.created");
    expectStreamEvents(feed);
    expect(feed.types).toContain("finding.created");
    feed.close();
  });

  it("streams coverage and scenario events in the StreamEvent shape", async () => {
    const feed = await openFeed("coverage", `target_id=${GRACIE_ID}`);
    const page = (
      await exchange({
        method: "GET",
        template: "/api/v1/scenarios",
        query: `target_id=${GRACIE_ID}&status=accepted&limit=1`,
        status: 200,
      })
    ).json as { items: Array<{ id: string }> };
    const scenarioId = page.items[0]?.id ?? "";
    for (const status of ["quarantined", "accepted"]) {
      await exchange({
        method: "PATCH",
        template: "/api/v1/scenarios/{scenario_id}",
        params: { scenario_id: scenarioId },
        body: { status },
        status: 200,
      });
    }
    await feed.waitForType("scenario.changed");
    expectStreamEvents(feed);
    feed.close();
  });

  it("streams run and finding events on the home feed in the StreamEvent shape", async () => {
    const feed = await openFeed("home", `target_id=${GRACIE_ID}`);
    await emitFinding("created");
    await client.startInlineRun({ feature_ids: ["smart_log.read.open_maintenance"] });
    await client.control.settle();
    await feed.waitForType("run.finished");
    expectStreamEvents(feed);
    feed.close();
    const unfiltered = await openFeed("home");
    unfiltered.close();
  });

  it.each(["findings", "coverage", "home"])(
    "answers the declared errors of the %s feed",
    async (name) => {
      const template = `/api/v1/feeds/${name}`;
      await exchange({ method: "GET", template, as: "anonymous", status: 401 });
      await exchange({ method: "GET", template, query: "bogus=1", status: 422 });
      await exchange({ method: "GET", template, query: "target_id=nope", status: 422 });
    },
  );
});

describe("Stage 10: retention", () => {
  const POLICY = { steps_days: 30, artifacts_days: 14, run_events_days: 7 };

  it("reads the policy and the last sweep in every seeded state", async () => {
    for (const retention of ["with_sweep", "never_swept"]) {
      await fetch(`${running.baseUrl}/__mock/stage10/seed`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ variants: { retention } }),
      });
      await exchange({ method: "GET", template: "/api/v1/settings/retention", status: 200 });
    }
  });

  it("sets the policy, edge values included", async () => {
    for (const body of [
      POLICY,
      { steps_days: 1, artifacts_days: 1, run_events_days: 1 },
      { steps_days: 3650, artifacts_days: 3650, run_events_days: 3650 },
    ]) {
      await exchange({ method: "PUT", template: "/api/v1/settings/retention", body, status: 200 });
    }
    const state = (
      await exchange({ method: "GET", template: "/api/v1/settings/retention", status: 200 })
    ).json as { policy: typeof POLICY };
    expect(state.policy).toEqual({ steps_days: 3650, artifacts_days: 3650, run_events_days: 3650 });
  });

  it("answers the declared errors and rejects the bodies the schema rejects", async () => {
    const template = "/api/v1/settings/retention";
    await exchange({ method: "GET", template, as: "anonymous", status: 401 });
    await exchange({ method: "GET", template, as: "viewer", status: 403 });
    await exchange({ method: "GET", template, as: "member", status: 403 });
    const unknownQuery = await fetch(`${running.baseUrl}${template}?bogus=1`, {
      headers: await client.headers("admin"),
    });
    expect(unknownQuery.status).toBe(422);
    await exchange({ method: "PUT", template, body: POLICY, as: "anonymous", status: 401 });
    await exchange({ method: "PUT", template, body: POLICY, as: "member", status: 403 });
    for (const body of [
      {},
      { steps_days: 30, artifacts_days: 14 },
      { ...POLICY, steps_days: 0 },
      { ...POLICY, artifacts_days: 3651 },
      { ...POLICY, run_events_days: 1.5 },
      { ...POLICY, steps_days: "30" },
    ]) {
      await exchange({ method: "PUT", template, body, invalidBody: true, status: 422 });
    }
  });
});

describe("Stage 4: probes and settings", () => {
  it("lists the probe bank", async () => {
    await exchange({
      method: "GET",
      template: "/api/v1/probes",
      query: "limit=5&include_total=true",
      as: "viewer",
      status: 200,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/probes",
      query: "pack=generic&pack=llm_app&q=tone&sort=id",
      status: 200,
    });
    await exchange({ method: "GET", template: "/api/v1/probes", query: "pack=other", status: 422 });
    await exchange({
      method: "GET",
      template: "/api/v1/probes",
      as: "anonymous",
      status: 401,
    });
  });

  it("reads, patches, tests and sets secrets of the settings", async () => {
    await exchange({ method: "GET", template: "/api/v1/settings", as: "viewer", status: 200 });
    const patches: unknown[] = [
      {
        models: { judge: { effort: "high", max_usd: 0.1, model: "judge-1", timeout_seconds: 90 } },
      },
      { thresholds: { probe_confidence: 0.8, judge_escalate_below: 0.5, label_audit_rate: 0.2 } },
      { endpoints: { laya_url: "http://localhost:9000" } },
      { budgets: { default_max_usd: 7, default_max_minutes: 20, max_concurrency: 3 } },
      { models: { judge_tiebreak: { model: "tiebreak-1", effort: "minimal" } } },
      { notifications: { slack_enabled: false } },
      { policies: { flaky_quarantine_after: 5 } },
      { endpoints: { laya_url: null }, thresholds: { probe_confidence: null } },
      { models: { judge: { effort: null } } },
      {},
    ];
    for (const body of patches) {
      await exchange({
        method: "PATCH",
        template: "/api/v1/settings",
        body,
        status: 200,
      });
    }
    const invalid: unknown[] = [
      { thresholds: { probe_confidence: 1.5 } },
      { thresholds: { label_audit_rate: -0.1 } },
      { budgets: { default_max_usd: 0 } },
      { budgets: { max_concurrency: 0 } },
      { models: { judge: { effort: "extreme" } } },
      { models: { judge: { max_usd: -1 } } },
      { models: { judge: { model: "" } } },
      { endpoints: { laya_url: "" } },
      { endpoints: { unknown_url: "http://localhost:9000" } },
      { notifications: { slack_enabled: "no" } },
      { policies: { flaky_quarantine_after: 0 } },
      { budgets: "lots" },
    ];
    for (const body of invalid) {
      await exchange({
        method: "PATCH",
        template: "/api/v1/settings",
        body,
        invalidBody: true,
        status: 422,
      });
    }
    await exchange({
      method: "PATCH",
      template: "/api/v1/settings",
      body: { budgets: { max_concurrency: 2 } },
      as: "member",
      status: 403,
    });
    await exchange({ method: "GET", template: "/api/v1/settings", as: "anonymous", status: 401 });
    for (const name of ["openai_api_key", "anthropic_api_key", "slack_webhook_url"]) {
      await exchange({
        method: "PUT",
        template: "/api/v1/settings/secrets/{name}",
        params: { name },
        body: {
          value:
            name === "slack_webhook_url"
              ? "https://hooks.example.test/services/dev-only"
              : "dev-only-placeholder-value",
        },
        status: 200,
      });
      await exchange({
        method: "DELETE",
        template: "/api/v1/settings/secrets/{name}",
        params: { name },
        status: 204,
      });
    }
    for (const body of [{}, { value: "" }, { value: 5 }]) {
      await exchange({
        method: "PUT",
        template: "/api/v1/settings/secrets/{name}",
        params: { name: "openai_api_key" },
        body,
        invalidBody: true,
        status: 422,
      });
    }
    for (const name of ["not_a_secret", "smtp_password"]) {
      await exchange({
        method: "PUT",
        template: "/api/v1/settings/secrets/{name}",
        params: { name },
        body: { value: "x" },
        status: 422,
      });
    }
    await exchange({
      method: "DELETE",
      template: "/api/v1/settings/secrets/{name}",
      params: { name: "not_a_secret" },
      status: 422,
    });
    await exchange({
      method: "PUT",
      template: "/api/v1/settings/secrets/{name}",
      params: { name: "openai_api_key" },
      body: { value: "x" },
      as: "member",
      status: 403,
    });
    for (const service of ["laya", "openai", "anthropic", "temporal", "slack"]) {
      await exchange({
        method: "POST",
        template: "/api/v1/settings/test/{service}",
        params: { service },
        status: 200,
      });
    }
    await client.control.faults({ service_test_fail: true });
    await exchange({
      method: "POST",
      template: "/api/v1/settings/test/{service}",
      params: { service: "laya" },
      status: 200,
    });
    for (const service of ["not_a_service", "smtp"]) {
      await exchange({
        method: "POST",
        template: "/api/v1/settings/test/{service}",
        params: { service },
        status: 422,
      });
    }
    await exchange({
      method: "POST",
      template: "/api/v1/settings/test/{service}",
      params: { service: "laya" },
      as: "member",
      status: 403,
    });
  });

  it("reads settings in every seeded state", async () => {
    for (const settings of ["default", "overridden", "unconfigured"]) {
      await fetch(`${running.baseUrl}/__mock/stage4/seed`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ settings }),
      });
      await exchange({ method: "GET", template: "/api/v1/settings", status: 200 });
    }
  });
});

describe("Stage 4: labels", () => {
  it("reads the queue and stats, creates, replaces and deletes a label", async () => {
    const queue = (
      await exchange({
        method: "GET",
        template: "/api/v1/labels/queue",
        query: "limit=60&include_total=true",
        as: "viewer",
        status: 200,
      })
    ).json as LabelTaskPage;
    expect(queue.items.length).toBeGreaterThan(20);
    for (const query of [
      "subject_type=step&subject_type=judge_result",
      "reason=uncertain&reason=audit",
      `target_id=${STAGE_ONE_IDS.billing}`,
      `target_id=${GRACIE_ID}&limit=2&sort=created_at`,
    ]) {
      await exchange({ method: "GET", template: "/api/v1/labels/queue", query, status: 200 });
    }
    await exchange({ method: "GET", template: "/api/v1/labels/stats", as: "viewer", status: 200 });
    const task = queue.items[0];
    if (task === undefined) {
      throw new Error("the label queue is empty");
    }
    const body = { subject_type: task.subject_type, subject_id: task.subject_id, value: "fail" };
    const created = (
      await exchange({
        method: "POST",
        template: "/api/v1/labels",
        body: { ...body, note: "Looks wrong" },
        headers: key(),
        as: "member",
        status: 201,
      })
    ).json as Label;
    await exchange({
      method: "POST",
      template: "/api/v1/labels",
      body: { ...body, value: "pass", note: null },
      headers: key(),
      as: "member",
      status: 200,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/labels",
      body: { ...body, value: "uncertain" },
      as: "member",
      status: 200,
    });
    for (const query of [
      "",
      `subject_id=${task.subject_id}`,
      "subject_type=step&source=human&limit=5&include_total=true",
      `labeled_by=${MISSING_ID}`,
    ]) {
      await exchange({ method: "GET", template: "/api/v1/labels", query, status: 200 });
    }
    await exchange({ method: "GET", template: "/api/v1/labels/stats", status: 200 });
    await exchange({
      method: "DELETE",
      template: "/api/v1/labels/{label_id}",
      params: { label_id: created.id },
      as: "member",
      status: 204,
    });
    await exchange({
      method: "DELETE",
      template: "/api/v1/labels/{label_id}",
      params: { label_id: created.id },
      as: "member",
      status: 404,
    });
  });

  it("answers the declared errors and rejects the bodies the schema rejects", async () => {
    const subject = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3bc001";
    await exchange({
      method: "POST",
      template: "/api/v1/labels",
      body: { subject_type: "step", subject_id: subject, value: "pass" },
      headers: key(),
      as: "viewer",
      status: 403,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/labels",
      body: { subject_type: "step", subject_id: subject, value: "pass" },
      headers: key(),
      as: "anonymous",
      status: 401,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/labels",
      body: { subject_type: "step", subject_id: "x", value: "pass" },
      invalidBody: "format",
      headers: key(),
      as: "member",
      status: 422,
    });
    const invalidBodies: unknown[] = [
      { subject_type: "nope", subject_id: subject, value: "pass" },
      { subject_type: "step", subject_id: subject, value: "great" },
      { subject_type: "step", subject_id: subject, value: "pass", note: "x".repeat(1001) },
      { subject_type: "step", subject_id: subject },
    ];
    for (const body of invalidBodies) {
      await exchange({
        method: "POST",
        template: "/api/v1/labels",
        body,
        invalidBody: true,
        headers: key(),
        as: "member",
        status: 422,
      });
    }
    await exchange({
      method: "DELETE",
      template: "/api/v1/labels/{label_id}",
      params: { label_id: "nope" },
      as: "member",
      status: 422,
    });
    await exchange({
      method: "DELETE",
      template: "/api/v1/labels/{label_id}",
      params: { label_id: MISSING_ID },
      as: "viewer",
      status: 403,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/labels/queue",
      query: "reason=boredom",
      status: 422,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/labels",
      query: "source=robot",
      status: 422,
    });
    await exchange({
      method: "GET",
      template: "/api/v1/labels/stats",
      as: "anonymous",
      status: 401,
    });
  });
});

describe("request boundaries of the generated schemas", () => {
  it("accepts the edge values the request schemas allow", async () => {
    const valid = client.planBody();
    await exchange({
      method: "POST",
      template: "/api/v1/plans/preview",
      body: {
        ...valid,
        name: "n".repeat(120),
        selection: {
          ...valid.selection,
          k: 10,
          budget: { max_usd: 0, max_minutes: 1 },
        },
      },
      status: 200,
    });
    await exchange({
      method: "POST",
      template: "/api/v1/runs",
      body: { plan_id: STAGE_TWO_IDS.plans.smartLog, max_concurrency: 1 },
      headers: key(),
      status: 202,
    });
    const subject = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3bc001";
    await exchange({
      method: "POST",
      template: "/api/v1/labels",
      body: { subject_type: "step", subject_id: subject, value: "pass", note: "n".repeat(1000) },
      as: "member",
      status: 201,
    });
    await exchange({
      method: "PUT",
      template: "/api/v1/settings/secrets/{name}",
      params: { name: "openai_api_key" },
      body: { value: "s".repeat(4096) },
      status: 200,
    });
    const edgePatches: unknown[] = [
      { models: { judge: { max_usd: 0, timeout_seconds: 1 } } },
      { thresholds: { probe_confidence: 0, judge_escalate_below: 1, label_audit_rate: 0 } },
      { budgets: { default_max_usd: 0.01, default_max_minutes: 1, max_concurrency: 1 } },
      { endpoints: { laya_url: `http://laya.example.test/${"a".repeat(2000)}` } },
      { policies: { flaky_quarantine_after: 1 } },
    ];
    for (const body of edgePatches) {
      await exchange({ method: "PATCH", template: "/api/v1/settings", body, status: 200 });
    }
  });

  it("rejects the values just beyond the edge", async () => {
    const valid = client.planBody();
    const planBodies: unknown[] = [
      { ...valid, name: "n".repeat(121) },
      { ...valid, selection: { ...valid.selection, budget: { max_usd: 1, max_minutes: 0 } } },
      { ...valid, selection: { ...valid.selection, k: 0 } },
    ];
    for (const body of planBodies) {
      await exchange({
        method: "POST",
        template: "/api/v1/plans/preview",
        body,
        invalidBody: true,
        status: 422,
      });
    }
    await exchange({
      method: "PUT",
      template: "/api/v1/settings/secrets/{name}",
      params: { name: "openai_api_key" },
      body: { value: "s".repeat(4097) },
      invalidBody: true,
      status: 422,
    });
    const patches: unknown[] = [
      { models: { judge: { timeout_seconds: 0 } } },
      { models: { judge: { max_usd: -0.01 } } },
      { models: { judge: { unknown: 1 } } },
      { models: { bogus: { effort: "low" } } },
      { thresholds: { probe_confidence: 1.01 } },
      { thresholds: { judge_escalate_below: -0.01 } },
      { budgets: { default_max_minutes: 0 } },
      { budgets: { default_max_usd: 0 } },
      { endpoints: { laya_url: `http://laya.example.test/${"a".repeat(2100)}` } },
      { policies: { flaky_quarantine_after: 0 } },
      { unknown: {} },
    ];
    for (const body of patches) {
      await exchange({
        method: "PATCH",
        template: "/api/v1/settings",
        body,
        invalidBody: true,
        status: 422,
      });
    }
  });
});

describe("faulted runs", () => {
  it("emits conforming events for a budget breach and flaky verdicts", async () => {
    await client.control.faults({ budget_exhausted: 1, verdict_flaky: true });
    const handle = (
      await exchange({
        method: "POST",
        template: "/api/v1/runs",
        body: { plan_id: STAGE_TWO_IDS.plans.apiSweep },
        headers: key(),
        status: 202,
      })
    ).json as { run_id: string };
    await settleAll();
    const run = (
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}",
        params: { run_id: handle.run_id },
        status: 200,
      })
    ).json as Run;
    expect(run.status).toBe("budget_exceeded");
    for (const template of [
      "/api/v1/runs/{run_id}/stats",
      "/api/v1/runs/{run_id}/invariants",
      "/api/v1/runs/{run_id}/report",
      "/api/v1/runs/{run_id}/report.html",
    ] as const) {
      await exchange({
        method: "GET",
        template,
        params: { run_id: handle.run_id },
        status: 200,
        mediaType: template.endsWith(".html") ? "text/html" : undefined,
      });
    }
    await exchange({
      method: "GET",
      template: "/api/v1/runs/{run_id}/diff",
      params: { run_id: handle.run_id },
      query: `against=${STAGE_TWO_IDS.runs.completed}`,
      status: 200,
    });
    const events = (await client.getEvents(handle.run_id)) as Array<Record<string, unknown>>;
    expect(events.some((event) => event.type === "budget.exhausted")).toBe(true);
    for (const event of events) {
      expectConforming(
        contract.checkSchema("StreamEvent", event),
        `${String(event.type)}#${String(event.seq)}`,
      );
    }
    const scenarios = (
      await exchange({
        method: "GET",
        template: "/api/v1/runs/{run_id}/scenarios",
        params: { run_id: handle.run_id },
        query: "limit=200",
        status: 200,
      })
    ).json as RunScenarioPage;
    for (const scenario of scenarios.items) {
      await exchange({
        method: "GET",
        template: "/api/v1/run-scenarios/{run_scenario_id}",
        params: { run_scenario_id: scenario.id },
        status: 200,
      });
    }
  });

  it("serves an expired artifact url once under the artifact_expired fault", async () => {
    await client.control.faults({ artifact_expired: true });
    await exchange({
      method: "GET",
      template: "/api/v1/steps/{step_id}",
      params: { step_id: seededStep("browserClick") },
      status: 200,
    });
  });
});

describe("coverage of the OpenAPI document", () => {
  it("exercises every Stage 2 to 4 operation or lists it as skipped with a reason", () => {
    const document = contract.operations();
    const staged = document.filter(({ path }) =>
      STAGE_PATH_PATTERNS.some((pattern) => pattern.test(path)),
    );
    expect(staged.length).toBeGreaterThan(40);
    const labels = staged.map(({ method, path }) => `${method.toUpperCase()} ${path}`);
    const missing = labels.filter((label) => !covered.has(label) && !(label in SKIPPED_OPERATIONS));
    if (missing.length > 0) {
      throw new Error(`operations neither exercised nor skipped: ${missing.join(" | ")}`);
    }
    const staleSkips = Object.keys(SKIPPED_OPERATIONS).filter(
      (label) => !labels.includes(label) || covered.has(label),
    );
    expect(staleSkips, "skip entries that no longer apply").toEqual([]);
    const unknownCovered = [...covered].filter((label) => !labels.includes(label));
    expect(unknownCovered).toEqual([]);
  });

  it("serves no route that the OpenAPI document does not declare", () => {
    const declared = new Set(
      contract.operations().map(({ method, path }) => `${method.toUpperCase()} ${path}`),
    );
    const served = servedRoutes();
    expect(served.length).toBeGreaterThan(90);
    expect(
      served.filter((label) => !declared.has(label)),
      "mock routes the real API does not have",
    ).toEqual([]);
  });

  it.each(Object.keys(SKIPPED_OPERATIONS))(
    "still has no mock handler for the skipped operation %s",
    async (label) => {
      const [method, template] = label.split(" ") as [Method, string];
      const path = fill(template, {
        target_id: GRACIE_ID,
        seed_id: MISSING_ID,
        run_id: MISSING_ID,
        scenario_id: MISSING_ID,
      });
      const headers = {
        ...(await client.headers("admin")),
        ...(method === "POST" ? { "Content-Type": "application/json", ...key() } : {}),
      };
      const response = await fetch(`${running.baseUrl}${path}`, {
        method,
        headers,
        body: method === "POST" ? JSON.stringify({}) : undefined,
      });
      expect([404, 405, 501], `${label} now answers ${response.status}; cover it above`).toContain(
        response.status,
      );
      const body = (await response.json()) as { error?: { code?: string } };
      expect(["not_found", "method_not_allowed", "not_implemented"]).toContain(body.error?.code);
    },
  );
});
