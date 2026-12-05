import { http } from "msw";
import type { GateDecision } from "@/lib/api/types";
import { conflict } from "../factories/errors";
import { QueryReader } from "../factories/pagination";
import { pathUuid } from "../stage1/support";
import { isTerminal, requireRunEntry } from "../stage2/support";
import { api, jsonResponse, requireUser, type ApiContext } from "./api";

const SCENARIO_IDS = [
  "0198f6f2-5a01-7a10-8c11-2d3e4f5a6b01",
  "0198f6f2-5a02-7a10-8c11-2d3e4f5a6b02",
  "0198f6f2-5a03-7a10-8c11-2d3e4f5a6b03",
  "0198f6f2-5a04-7a10-8c11-2d3e4f5a6b04",
] as const;

const RUN_SCENARIO_IDS = [
  "0198f6f2-5b01-7a10-8c11-2d3e4f5a6b01",
  "0198f6f2-5b02-7a10-8c11-2d3e4f5a6b02",
  "0198f6f2-5b03-7a10-8c11-2d3e4f5a6b03",
  "0198f6f2-5b04-7a10-8c11-2d3e4f5a6b04",
] as const;

const FINDING_IDS = [
  "0198f6f2-5c01-7a10-8c11-2d3e4f5a6b01",
  "0198f6f2-5c02-7a10-8c11-2d3e4f5a6b02",
  "0198f6f2-5c03-7a10-8c11-2d3e4f5a6b03",
  "0198f6f2-5c04-7a10-8c11-2d3e4f5a6b04",
] as const;

export function buildGateDecision(runId: string): GateDecision {
  return {
    run_id: runId,
    status: "fail",
    exit_code: 1,
    blocked: [
      {
        scenario_id: SCENARIO_IDS[0],
        run_scenario_id: RUN_SCENARIO_IDS[0],
        finding_id: FINDING_IDS[0],
        title: "Open issue count is wrong",
        finding_class: "wrong_result",
        severity: "high",
        reason: "a wrong result finding at high severity blocks under the policy",
        waived_until: null,
        waived_by: null,
      },
    ],
    advisory: [
      {
        scenario_id: SCENARIO_IDS[1],
        run_scenario_id: RUN_SCENARIO_IDS[1],
        finding_id: FINDING_IDS[1],
        title: "Issue list renders slowly",
        finding_class: "performance",
        severity: "low",
        reason: "performance findings only advise under the policy",
        waived_until: null,
        waived_by: null,
      },
    ],
    waived: [
      {
        scenario_id: SCENARIO_IDS[2],
        run_scenario_id: RUN_SCENARIO_IDS[2],
        finding_id: FINDING_IDS[2],
        title: "Export drops the last row",
        finding_class: "wrong_result",
        severity: "medium",
        reason: "known gap, waived until 2026-12-01: the export is rewritten in December",
        waived_until: "2026-12-01T00:00:00.000Z",
        waived_by: "Asha Rao",
      },
    ],
    shadowed: [
      {
        scenario_id: SCENARIO_IDS[3],
        run_scenario_id: RUN_SCENARIO_IDS[3],
        finding_id: FINDING_IDS[3],
        title: "New invoice scenario",
        finding_class: "wrong_result",
        severity: "high",
        reason: "the scenario is in shadow, so it is reported and does not count for the gate",
        waived_until: null,
        waived_by: null,
      },
    ],
    uncertain: [],
    policy: {
      block_classes: ["wrong_result", "security_boundary", "server_error", "safety_claim"],
      advise_classes: [
        "invariant_violation",
        "performance",
        "accessibility",
        "flaky",
        "contract",
        "harness",
      ],
      block_min_severity: "low",
      shadow_passes_required: 3,
      block_uncertain: true,
    },
    summary: "The gate fails with 1 blocking item (1 advisory, 1 waived, 1 in shadow).",
  };
}

async function readGate(context: ApiContext): Promise<Response> {
  await requireUser(context, "viewer");
  new QueryReader(context.url.searchParams).finish();
  const entry = requireRunEntry(context, pathUuid(context, "run_id"));
  if (!isTerminal(entry.run.status)) {
    throw conflict("run_not_finished", "The gate decision exists once the run has finished");
  }
  return jsonResponse(buildGateDecision(entry.run.id));
}

export const gateHandlers = [http.get("*/api/v1/runs/:run_id/gate", api(readGate))];
