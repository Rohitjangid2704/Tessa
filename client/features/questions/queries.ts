import { queryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";
import type { QuestionStatus } from "@/lib/api/types";

export const QUESTIONS_STALE_TIME_MS = 15_000;

export const QUESTION_FILTERS = ["open", "answered", "all"] as const;

export type QuestionFilter = (typeof QUESTION_FILTERS)[number];

export interface QuestionListFilters {
  status?: QuestionStatus;
  feature_id?: string;
}

export function filtersOf(filter: QuestionFilter): QuestionListFilters {
  return filter === "all" ? {} : { status: filter };
}

export function questionsQuery(targetId: string, filters: QuestionListFilters = {}) {
  return queryOptions({
    queryKey: qk.questions(targetId, filters),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/targets/{target_id}/questions", {
          params: {
            path: { target_id: targetId },
            query: {
              ...filters,
              status: filters.status === undefined ? undefined : [filters.status],
            },
          },
          signal,
        }),
      ),
    staleTime: QUESTIONS_STALE_TIME_MS,
    meta: INLINE_ERROR_META,
  });
}
