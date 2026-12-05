import { queryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";

export const TRUST_STALE_TIME_MS = 15_000;

export type TrustScope = { runId: string } | { targetId: string | null };

export function trustQuery(scope: TrustScope) {
  const runId = "runId" in scope ? scope.runId : null;
  const targetId = "targetId" in scope ? scope.targetId : null;
  return queryOptions({
    queryKey: qk.trust(runId, targetId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/trust", {
          params: {
            query: {
              ...(runId === null ? {} : { run_id: runId }),
              ...(targetId === null ? {} : { target_id: targetId }),
            },
          },
          signal,
        }),
      ),
    staleTime: TRUST_STALE_TIME_MS,
    meta: INLINE_ERROR_META,
  });
}
