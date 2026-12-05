import { queryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import type { DemoRead } from "@/lib/api/types";
import { unwrap } from "@/lib/api/unwrap";

export const DEMO_POLL_MS = 2_000;

export function demoQuery() {
  return queryOptions({
    queryKey: qk.demo(),
    queryFn: ({ signal }): Promise<DemoRead> => unwrap(api.GET("/api/v1/demo", { signal })),
    refetchInterval: (query) => (query.state.data?.state === "running" ? DEMO_POLL_MS : false),
    meta: INLINE_ERROR_META,
  });
}
