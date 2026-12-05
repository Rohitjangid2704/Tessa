import { http } from "msw";
import { api, jsonResponse, requireUser, type ApiContext } from "./api";

async function readTrust(context: ApiContext): Promise<Response> {
  await requireUser(context, "viewer");
  return jsonResponse({
    suite_power: 0.75,
    mutants: 8,
    mutation_measured_at: "2026-09-29T21:14:03.000Z",
    judge_agreement: 0.62,
    judge_labels: 41,
    verdicts_by_tier: { code: 120, laya: 14, judge: 9, human: 3 },
    uncertain: 4,
    pass_hat_k: 0.88,
    flaky_rate: 0.03,
  });
}

export const trustHandlers = [http.get("*/api/v1/trust", api(readTrust))];
