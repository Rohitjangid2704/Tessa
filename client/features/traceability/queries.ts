import { queryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";

export const TRACEABILITY_STALE_TIME_MS = 15_000;

export function traceabilityQuery(targetId: string) {
  return queryOptions({
    queryKey: qk.traceability(targetId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/targets/{target_id}/traceability", {
          params: { path: { target_id: targetId } },
          signal,
        }),
      ),
    staleTime: TRACEABILITY_STALE_TIME_MS,
    meta: INLINE_ERROR_META,
  });
}
