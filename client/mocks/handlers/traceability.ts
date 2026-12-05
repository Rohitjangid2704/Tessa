import { http } from "msw";
import { stableId } from "../stage2/ids";
import type { TraceabilityScenario, TraceabilityView } from "@/lib/api/types";
import { api, jsonResponse, pathParam, requireUser, type ApiContext } from "./api";

export const DEMO_BUNDLE_ID = stableId("traceability_bundle", "demo");

const BUNDLE_ID = DEMO_BUNDLE_ID;
const LAST_RUN_ID = stableId("seed_run", "completed");

const PASS = {
  status: "pass",
  tier: "code",
  confidence: null,
  reason: null,
  reason_code: null,
  skip_reason: null,
} as const satisfies NonNullable<TraceabilityScenario["last_verdict"]>;

const FAIL = {
  ...PASS,
  status: "fail",
  reason: "The expectation on the response status did not hold",
} as const satisfies NonNullable<TraceabilityScenario["last_verdict"]>;

function scenario(
  key: string,
  title: string,
  extra: Partial<TraceabilityScenario> = {},
): TraceabilityScenario {
  return {
    scenario_id: stableId("traceability_scenario", key),
    key,
    title,
    status: "accepted",
    broken_requirement: false,
    last_verdict: PASS,
    last_run_id: LAST_RUN_ID,
    ...extra,
  };
}

function buildView(targetId: string): TraceabilityView {
  return {
    target_id: targetId,
    bundle_id: BUNDLE_ID,
    criteria: [
      {
        id: "AC-1",
        feature_id: "guest_requests.flow.request_and_track",
        statement: "A guest who asks for a towel sees the request in the list at once.",
        origin: { kind: "requirement", ref: "REQ-12", by: null },
        scenarios: [scenario("towel_flow", "A guest asks for a towel and tracks the request")],
      },
      {
        id: "AC-2",
        feature_id: "smart_log.write.close_issue",
        statement: "Closing an issue records who closed it and when.",
        origin: { kind: "user_story", ref: "US-7", by: null },
        scenarios: [
          scenario(
            "close_issue_command",
            "Closing an issue works when the request is a plain command",
          ),
        ],
      },
      {
        id: "AC-3",
        feature_id: "streaming.job.escalation_sweep",
        statement: "The escalation sweep marks a request once, however often it runs.",
        origin: { kind: "ticket", ref: "GRACIE-142", by: null },
        scenarios: [
          scenario("escalation_once", "The escalation sweep marks a request exactly once", {
            broken_requirement: true,
            last_verdict: FAIL,
          }),
        ],
      },
      {
        id: "AC-4",
        feature_id: "reports.read.occupancy_summary",
        statement: "A manager reads the occupancy of their own site only.",
        origin: { kind: "answer", ref: null, by: "Dana Reyes" },
        scenarios: [],
      },
    ],
    criteria_without_scenarios: ["AC-4"],
    scenarios_without_criteria: [
      scenario("login_empty_password", "Staff login rejects an empty password"),
    ],
    coverage: { cells_total: 24, cells_covered: 9, cells_proving_criteria: 4 },
  };
}

async function readTraceability(context: ApiContext): Promise<Response> {
  await requireUser(context, "viewer");
  return jsonResponse(buildView(pathParam(context, "target_id")));
}

export const traceabilityHandlers = [
  http.get("*/api/v1/targets/:target_id/traceability", api(readTraceability)),
];
