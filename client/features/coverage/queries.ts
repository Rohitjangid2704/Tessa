import { queryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { cursorInfiniteOptions } from "@/lib/api/pagination";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";
import { COVERAGE_SCENARIOS_PAGE_SIZE } from "./schemas";

export const COVERAGE_STALE_TIME_MS = 15_000;

export interface CoverageScope {
  targetId: string;
  planId: string | null;
}

export function coverageQuery({ targetId, planId }: CoverageScope) {
  return queryOptions({
    queryKey: qk.coverage.map(targetId, planId, {}),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/coverage", {
          params: { query: { target_id: targetId, plan_id: planId ?? undefined } },
          signal,
        }),
      ),
    staleTime: COVERAGE_STALE_TIME_MS,
    meta: INLINE_ERROR_META,
  });
}

export function cellScenariosQuery(targetId: string, cellId: string) {
  return cursorInfiniteOptions({
    queryKey: qk.scenarios.list({
      target_id: targetId,
      cell_id: cellId,
      limit: COVERAGE_SCENARIOS_PAGE_SIZE,
    }),
    fetchPage: ({ cursor, signal }) =>
      unwrap(
        api.GET("/api/v1/scenarios", {
          params: {
            query: {
              target_id: targetId,
              cell_id: cellId,
              cursor,
              limit: COVERAGE_SCENARIOS_PAGE_SIZE,
              include_total: true,
            },
          },
          signal,
        }),
      ),
  });
}
