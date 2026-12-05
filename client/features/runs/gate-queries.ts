import { queryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";

export const GATE_STALE_TIME_MS = 15_000;

export function runGateQuery(runId: string, finished: boolean) {
  return queryOptions({
    queryKey: qk.runs.gate(runId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/runs/{run_id}/gate", {
          params: { path: { run_id: runId } },
          signal,
        }),
      ),
    enabled: finished,
    staleTime: GATE_STALE_TIME_MS,
    meta: INLINE_ERROR_META,
  });
}
