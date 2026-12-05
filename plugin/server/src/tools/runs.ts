import { z } from "zod";
import { unwrap, unwrapOptional } from "../client";
import { cutList, cutValue, fitCutBytes } from "../cut";
import { localError } from "../errors";
import type { Schemas } from "../types";
import { defineTool, type ToolContext } from "./define";

export const TERMINAL_STATUSES = new Set(["completed", "failed", "canceled", "budget_exceeded"]);

const FAST_POLL_MILLISECONDS = 1000;
const SLOW_POLL_MILLISECONDS = 5000;
const FAST_POLL_WINDOW_MILLISECONDS = 30_000;
const DEFAULT_WAIT_SECONDS = 300;
const MAX_WAIT_SECONDS = 1800;
const SCENARIO_DETAIL_LIMIT = 10;
const FAILING_STEPS_PER_SCENARIO = 5;
const DIFF_ITEM_LIMIT = 100;
const STEP_PROBE_LIMIT = 30;
const FAILING_VERDICTS = new Set(["fail", "uncertain", "flaky"]);

export function summariseRun(run: Schemas["Run"]) {
  const scenarioIds = run.config_snapshot?.scenario_ids;
  return {
    id: run.id,
    kind: run.kind,
    status: run.status,
    terminal: TERMINAL_STATUSES.has(run.status),
    trigger: run.trigger,
    target_id: run.target_id,
    plan_id: run.plan_id,
    bundle_id: run.bundle_id,
    read_only: run.read_only,
    subset: Array.isArray(scenarioIds) && scenarioIds.length > 0,
    created_at: run.created_at,
    started_at: run.started_at,
    finished_at: run.finished_at,
    counters: run.counters,
    budget: run.budget,
  };
}

function summariseVerdict(verdict: Schemas["Verdict"] | null | undefined) {
  if (!verdict) {
    return null;
  }
  return {
    status: verdict.status,
    tier: verdict.tier,
    reason_code: verdict.reason_code,
    reason: verdict.reason,
    confidence: verdict.confidence,
    skip_reason: verdict.skip_reason,
  };
}

function artifactUrl(context: ToolContext, url: string): string {
  return url.startsWith("/") ? `${context.api.baseUrl}${url}` : url;
}

const BASE_URL_OVERRIDE_MAX_LENGTH = 500;
const MARKER_PATH_MAX_LENGTH = 200;
const MARKER_PATH_PATTERN = /^\/([^/\s\\][^\s\\]*)?$/;
const MARKER_TEXT_MAX_LENGTH = 200;
const COMMIT_SHA_PATTERN = /^[0-9a-f]{7,40}$/;
const OVERLAY_MAX_ENTRIES = 50;
const OVERLAY_NAME_MAX_LENGTH = 200;
const OVERLAY_VALUE_MAX_LENGTH = 65_536;

type PreviewRunFields = {
  base_url_override?: string;
  marker?: { path: string; expected_text: string };
  commit_sha?: string;
  environment_overlay?: Record<string, string>;
};

function httpOrigin(value: string): string | null {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return null;
  }
  const isHttp = url.protocol === "http:" || url.protocol === "https:";
  const isBare = url.pathname === "/" && url.search === "" && url.hash === "";
  return isHttp && isBare && url.username === "" && url.password === "" ? url.origin : null;
}

const baseUrlOverride = z
  .string()
  .min(1)
  .max(BASE_URL_OVERRIDE_MAX_LENGTH)
  .refine(
    (value) => httpOrigin(value) !== null,
    "base_url_override is an http or https origin without a path, query or credentials",
  );

const previewMarker = z.strictObject({
  path: z
    .string()
    .min(1)
    .max(MARKER_PATH_MAX_LENGTH)
    .regex(MARKER_PATH_PATTERN, "marker.path starts with a single / and holds no whitespace or backslash"),
  expected_text: z.string().min(1).max(MARKER_TEXT_MAX_LENGTH),
});

const environmentOverlay = z
  .record(
    z.string().min(1).max(OVERLAY_NAME_MAX_LENGTH),
    z.string().min(1).max(OVERLAY_VALUE_MAX_LENGTH),
  )
  .refine(
    (overlay) => Object.keys(overlay).length <= OVERLAY_MAX_ENTRIES,
    `environment_overlay holds at most ${OVERLAY_MAX_ENTRIES} variables`,
  );

async function refuseOnProduction(
  context: ToolContext,
  targetId: string | undefined,
  given: string[],
): Promise<void> {
  if (given.length === 0) {
    return;
  }
  if (targetId === undefined) {
    throw localError(
      "invalid_arguments",
      `${given.join(" and ")} need a known target: pass target_id with scenario_ids, or call get_target first`,
    );
  }
  const target = await unwrap(
    context.api.client.GET("/api/v1/targets/{target_id}", { params: { path: { target_id: targetId } } }),
  );
  if (target.tier === "production") {
    throw localError(
      "production_refused",
      `${given.join(" and ")} are not allowed on a production target; Tessa never aims a run at a production URL or overlays its environment`,
    );
  }
}

export const startRun = defineTool({
  name: "start_run",
  title: "Start run",
  description:
    "Write (spends model and runtime budget; ask the user first). Starts a run from a saved plan_id, from a scenario subset (target_id plus scenario_ids, at most 50 accepted scenarios, invariants and fuzz are skipped), or from an inline plan object. reset_seed true resets the QA data with the bundle's seed reset script before the seed gate checks the seed hash; without it, data written by an earlier run fails the gate with a seed mismatch. A bundle without a seed or a reset script refuses it with 409 target_not_ready (detail seed_missing or hook_missing), another active suite or seed run of the target with 409 conflict (detail active_run), and production always. Preview run: base_url_override (an http or https origin such as https://pr-42.preview.example.test, no path) aims every URL of this one run at a deployment of a branch instead of the shared QA target; the seed and oracle connections stay those of the target. marker (path with a leading slash, plus expected_text) is a route the run reads first to prove which build answers; commit_sha (7 to 40 lowercase hex digits) is the commit that build was made from and is what a passing run records as verified on that commit. environment_overlay (at most 50 name to value pairs) replaces those variables for this run only, for a preview with its own database; its values are secrets: pass only values the user gave, and they are never shown or logged. base_url_override and environment_overlay are refused here, before any request to the run route, on a production target. A pass on a preview marks a finding verified; it does not resolve it. Returns the run handle; use wait_run next.",
  access: "write",
  idempotent: false,
  input: {
    plan_id: z.string().uuid().optional(),
    target_id: z.string().uuid().optional().describe("Required with scenario_ids"),
    scenario_ids: z.array(z.string().uuid()).min(1).max(50).optional(),
    plan: z.record(z.string(), z.unknown()).optional().describe("Inline plan, same shape as a saved plan"),
    reset_seed: z
      .boolean()
      .optional()
      .describe("Reset the QA data with the seed reset script before the seed gate; default false"),
    max_concurrency: z.number().int().min(1).max(64).optional(),
    base_url_override: baseUrlOverride
      .optional()
      .describe("Origin of a preview deployment that replaces the origin of every URL variable for this run"),
    marker: previewMarker
      .optional()
      .describe("Route of the preview that shows which build is deployed, and the text it must contain"),
    commit_sha: z
      .string()
      .regex(COMMIT_SHA_PATTERN, "commit_sha is 7 to 40 lowercase hex digits")
      .optional()
      .describe("Commit the preview was built from; a pass records the finding as verified on it"),
    environment_overlay: environmentOverlay
      .optional()
      .describe("Variable name to value, for this run only; values are secrets"),
  },
  async handler(context, args) {
    const modes = [
      args.plan_id !== undefined,
      args.scenario_ids !== undefined,
      args.plan !== undefined,
    ].filter(Boolean).length;
    if (modes !== 1) {
      throw localError(
        "invalid_arguments",
        "Pass exactly one of plan_id, scenario_ids with target_id, or plan",
      );
    }
    if (args.scenario_ids !== undefined && args.target_id === undefined) {
      throw localError("invalid_arguments", "scenario_ids need target_id");
    }
    for (const value of Object.values(args.environment_overlay ?? {})) {
      context.redactor.addLiteral(value);
    }
    const aimed = [
      ...(args.base_url_override === undefined ? [] : ["base_url_override"]),
      ...(args.environment_overlay === undefined ? [] : ["environment_overlay"]),
    ];
    await refuseOnProduction(context, args.target_id ?? context.session.state.targetId, aimed);
    const preview: PreviewRunFields = {};
    if (args.base_url_override !== undefined) {
      preview.base_url_override = httpOrigin(args.base_url_override) ?? args.base_url_override;
    }
    if (args.marker !== undefined) {
      preview.marker = args.marker;
    }
    if (args.commit_sha !== undefined) {
      preview.commit_sha = args.commit_sha;
    }
    if (args.environment_overlay !== undefined) {
      preview.environment_overlay = args.environment_overlay;
    }
    const body: Schemas["RunCreate"] & PreviewRunFields = {
      plan_id: args.plan_id,
      plan: args.plan as Schemas["PlanCreate"] | undefined,
      scenario_ids: args.scenario_ids,
      target_id: args.scenario_ids ? args.target_id : undefined,
      reset_seed: args.reset_seed ?? false,
      max_concurrency: args.max_concurrency,
      ...preview,
    };
    const handle = await unwrap(
      context.api.client.POST("/api/v1/runs", {
        params: { header: { "Idempotency-Key": context.generateId() } },
        body,
      }),
    );
    return {
      run_id: handle.run_id,
      status: handle.status,
      kind: handle.kind,
      workflow_id: handle.workflow_id,
      created_at: handle.created_at,
    };
  },
});

export const waitRun = defineTool({
  name: "wait_run",
  title: "Wait for run",
  description:
    "Read. Polls a run until it is completed, failed, canceled or budget_exceeded, or until timeout_s passes (default 300, at most 1800). Returns the run with counters and timed_out. A timed out call is not a result: call it again or report the last state.",
  access: "read",
  input: {
    run_id: z.string().uuid(),
    timeout_s: z.number().int().min(1).max(MAX_WAIT_SECONDS).optional(),
  },
  async handler(context, args) {
    const timeoutMilliseconds = (args.timeout_s ?? DEFAULT_WAIT_SECONDS) * 1000;
    const startedAt = context.clock.now();
    for (;;) {
      const run = await unwrap(
        context.api.client.GET("/api/v1/runs/{run_id}", { params: { path: { run_id: args.run_id } } }),
      );
      const elapsed = context.clock.now() - startedAt;
      if (TERMINAL_STATUSES.has(run.status)) {
        return { run: summariseRun(run), timed_out: false, waited_ms: elapsed };
      }
      const remaining = timeoutMilliseconds - elapsed;
      if (remaining <= 0) {
        return { run: summariseRun(run), timed_out: true, waited_ms: elapsed };
      }
      const interval = elapsed < FAST_POLL_WINDOW_MILLISECONDS ? FAST_POLL_MILLISECONDS : SLOW_POLL_MILLISECONDS;
      await context.clock.sleep(Math.min(interval, remaining));
    }
  },
});

function summariseStats(stats: Schemas["RunStats"]) {
  const families = cutList(stats.families, 20);
  const attention = stats.invariants.filter(
    (entry) => entry.fail > 0 || entry.flaky > 0 || entry.uncertain > 0,
  );
  return {
    k: stats.k,
    pass_hat_k: stats.pass_hat_k,
    flaky_rate: stats.flaky_rate,
    open_findings: stats.open_findings,
    cost_usd: stats.cost_usd,
    latency_ms: stats.latency_ms,
    tiers: stats.tiers,
    families: families.items,
    families_truncated: families.truncated,
    invariants_needing_attention: cutList(attention, 20).items,
  };
}

async function failingSteps(context: ToolContext, runScenarioId: string) {
  const detail = await unwrap(
    context.api.client.GET("/api/v1/run-scenarios/{run_scenario_id}", {
      params: { path: { run_scenario_id: runScenarioId } },
    }),
  );
  const flagged = detail.steps.filter(
    (step) =>
      (step.verdict && FAILING_VERDICTS.has(step.verdict.status)) ||
      step.tier0_failure_count > 0 ||
      step.ok === false,
  );
  return flagged.slice(0, FAILING_STEPS_PER_SCENARIO).map((step) => ({
    step_id: step.id,
    index: step.index,
    attempt: step.attempt,
    label: step.label,
    adapter: step.adapter,
    tier0_failure_count: step.tier0_failure_count,
    verdict: summariseVerdict(step.verdict),
  }));
}

export const getRun = defineTool({
  name: "get_run",
  title: "Get run",
  description:
    "Read. A run with counters, budget and stats, and its scenarios with verdicts and attempt counts. Scenarios that did not pass list their failing step ids (up to 10 scenarios); read them with get_step. Verdicts are exactly the ones Tessa returned.",
  access: "read",
  input: {
    run_id: z.string().uuid(),
    limit: z.number().int().min(1).max(200).optional().describe("Scenario page size, default 100"),
    only_not_passing: z.boolean().optional().describe("List only scenarios whose verdict is not pass"),
  },
  async handler(context, args) {
    const path = { run_id: args.run_id };
    const [run, stats, scenarios] = await Promise.all([
      unwrap(context.api.client.GET("/api/v1/runs/{run_id}", { params: { path } })),
      unwrapOptional(context.api.client.GET("/api/v1/runs/{run_id}/stats", { params: { path } })),
      unwrap(
        context.api.client.GET("/api/v1/runs/{run_id}/scenarios", {
          params: {
            path,
            query: {
              limit: args.limit ?? 100,
              verdict: args.only_not_passing ? ["fail", "flaky", "uncertain", "skipped"] : undefined,
            },
          },
        }),
      ),
    ]);
    const needsDetail = scenarios.items
      .filter((entry) => entry.verdict && FAILING_VERDICTS.has(entry.verdict.status))
      .slice(0, SCENARIO_DETAIL_LIMIT);
    const details = new Map<string, Awaited<ReturnType<typeof failingSteps>>>();
    await Promise.all(
      needsDetail.map(async (entry) => {
        details.set(entry.id, await failingSteps(context, entry.id));
      }),
    );
    return {
      run: summariseRun(run),
      stats: stats ? summariseStats(stats) : null,
      scenarios: scenarios.items.map((entry) => ({
        run_scenario_id: entry.id,
        scenario_id: entry.scenario_id,
        title: entry.title,
        family: entry.family,
        role: entry.role,
        interface_id: entry.interface_id,
        status: entry.status,
        verdict: summariseVerdict(entry.verdict),
        attempts_done: entry.attempts_done,
        attempts_total: entry.attempts_total,
        duration_ms: entry.duration_ms,
        failing_steps: details.get(entry.id) ?? null,
      })),
      scenarios_total: scenarios.total,
      has_more_scenarios: scenarios.next_cursor !== null,
    };
  },
});

export const getStep = defineTool({
  name: "get_step",
  title: "Get step",
  description:
    "Read. One recorded step: adapter, verdict with tier and reason, Tier-0 failures, judge and probe results, gold points, database checks, and the request, response and evidence each cut at 20 KB (truncated says which were cut). Artifacts come as signed URLs.",
  access: "read",
  input: {
    step_id: z.string().uuid(),
  },
  async handler(context, args) {
    const step = await unwrap(
      context.api.client.GET("/api/v1/steps/{step_id}", { params: { path: { step_id: args.step_id } } }),
    );
    const probes = cutList(step.probes, STEP_PROBE_LIMIT);
    const base = JSON.stringify({
      ...step,
      request: null,
      response: null,
      evidence: null,
      ask: null,
      answer: null,
      probes: probes.items,
    });
    const cutBytes = fitCutBytes(
      [step.request, step.response, step.evidence, step.ask, step.answer],
      Buffer.byteLength(base),
    );
    const request = cutValue(step.request, cutBytes);
    const response = cutValue(step.response, cutBytes);
    const evidence = cutValue(step.evidence, cutBytes);
    const ask = cutValue(step.ask, cutBytes);
    const answer = cutValue(step.answer, cutBytes);
    return {
      id: step.id,
      run_id: step.run_id,
      run_scenario_id: step.run_scenario_id,
      index: step.index,
      attempt: step.attempt,
      label: step.label,
      adapter: step.adapter,
      started_at: step.started_at,
      finished_at: step.finished_at,
      latency_ms: step.latency_ms,
      cost_usd: step.cost_usd,
      verdict: summariseVerdict(step.verdict),
      tier0: step.tier0,
      judge: step.judge,
      probes: probes.items,
      probes_total: probes.total,
      gold_points: step.gold_points,
      db_checks: step.db_checks,
      tools: step.tools,
      ask: ask.value,
      answer: answer.value,
      request: request.value,
      response: response.value,
      evidence: evidence.value,
      payload_purged: step.payload_purged,
      response_truncated_by_harness: step.response_truncated,
      truncated: {
        request: request.truncated,
        response: response.truncated,
        evidence: evidence.truncated,
        ask: ask.truncated,
        answer: answer.truncated,
        probes: probes.truncated,
        cut_bytes: cutBytes,
      },
      artifacts: step.artifacts.map((artifact) => ({
        id: artifact.id,
        kind: artifact.kind,
        mime: artifact.mime,
        size_bytes: artifact.size_bytes,
        expires_at: artifact.expires_at,
        url: artifactUrl(context, artifact.url),
      })),
    };
  },
});

export const runDiff = defineTool({
  name: "run_diff",
  title: "Run diff",
  description:
    "Read. Compares a run with another run (default: the previous completed run of the same plan): new failures, fixed, still failing, flaky changes, cost and latency deltas, and the changed scenarios.",
  access: "read",
  input: {
    run_id: z.string().uuid(),
    against: z.string().uuid().optional(),
  },
  async handler(context, args) {
    const diff = await unwrap(
      context.api.client.GET("/api/v1/runs/{run_id}/diff", {
        params: { path: { run_id: args.run_id }, query: { against: args.against } },
      }),
    );
    const items = cutList(diff.items, DIFF_ITEM_LIMIT);
    return {
      new_failures: diff.new_failures,
      fixed: diff.fixed,
      still_failing: diff.still_failing,
      flaky_changes: diff.flaky_changes,
      cost_delta_usd: diff.cost_delta_usd,
      latency_p50_delta_ms: diff.latency_p50_delta_ms,
      items: items.items.map((item) => ({
        category: item.category,
        title: item.title,
        family: item.family,
        role: item.role,
        interface_id: item.interface_id,
        scenario_id: item.scenario_id,
        run_scenario_id: item.run_scenario_id,
        comparable: item.comparable,
        before: summariseVerdict(item.before),
        after: summariseVerdict(item.after),
      })),
      items_total: items.total,
      items_truncated: items.truncated,
    };
  },
});

export const cancelRun = defineTool({
  name: "cancel_run",
  title: "Cancel run",
  description:
    "Write. Asks Tessa to cancel a queued or running run. The run ends as canceled after the current work stops.",
  access: "write",
  destructive: true,
  idempotent: true,
  input: {
    run_id: z.string().uuid(),
  },
  async handler(context, args) {
    const run = await unwrap(
      context.api.client.POST("/api/v1/runs/{run_id}/cancel", {
        params: { path: { run_id: args.run_id } },
      }),
    );
    return { run: summariseRun(run) };
  },
});
