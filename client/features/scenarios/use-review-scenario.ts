import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { isApiError } from "@/lib/api/errors";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";
import type { ReviewDecision, Scenario, ScenarioReviewCreate } from "@/lib/api/types";
import { applyScenarioToCache, invalidateScenarioViews } from "./cache";

export interface ReviewScenarioVariables {
  scenarioId: string;
  decision: ReviewDecision;
  note?: string;
  brokenRequirement?: boolean;
}

type ReviewBody = Omit<ScenarioReviewCreate, "broken_requirement"> & {
  broken_requirement?: boolean;
};

export function buildReviewBody({
  decision,
  note,
  brokenRequirement,
}: Omit<ReviewScenarioVariables, "scenarioId">): ReviewBody {
  if (decision === "reject") {
    return { decision, note };
  }
  return brokenRequirement === true ? { decision, note, broken_requirement: true } : { decision };
}

export function isReviewConflict(error: unknown): boolean {
  return isApiError(error) && error.status === 409;
}

export function useReviewScenario() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: INLINE_ERROR_META,
    mutationFn: ({ scenarioId, ...review }: ReviewScenarioVariables) =>
      unwrap(
        api.POST("/api/v1/scenarios/{scenario_id}/review", {
          params: { path: { scenario_id: scenarioId } },
          body: buildReviewBody(review) as ScenarioReviewCreate,
        }),
      ),
    onSuccess: (scenario: Scenario) => {
      applyScenarioToCache(queryClient, scenario);
      invalidateScenarioViews(queryClient, scenario.id);
    },
    onError: (error, { scenarioId }) => {
      if (isReviewConflict(error)) {
        void queryClient.invalidateQueries({ queryKey: qk.scenarios.detail(scenarioId) });
        void queryClient.invalidateQueries({ queryKey: qk.scenarios.lists() });
        void queryClient.invalidateQueries({ queryKey: qk.scenarios.provenance(scenarioId) });
      }
    },
  });
}
