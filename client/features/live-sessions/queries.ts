import { queryOptions } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";
import type { LiveSessionStatus } from "@/lib/api/types";

export const LIVE_SESSION_POLL_MS = 3_000;

export const SESSION_FILTERS = ["open", "finished", "all"] as const;

export type SessionFilter = (typeof SESSION_FILTERS)[number];

export interface SessionListFilters {
  status?: Extract<LiveSessionStatus, "open" | "finished">;
}

export function filtersOf(filter: SessionFilter): SessionListFilters {
  return filter === "all" ? {} : { status: filter };
}

export function liveSessionsQuery(targetId: string, filters: SessionListFilters = {}) {
  return queryOptions({
    queryKey: qk.liveSessions.list(targetId, filters),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/live-sessions", {
          params: {
            query: {
              target_id: targetId,
              status: filters.status === undefined ? undefined : [filters.status],
            },
          },
          signal,
        }),
      ),
    refetchInterval: (query) =>
      query.state.data?.items.some((session) => session.status === "open")
        ? LIVE_SESSION_POLL_MS
        : false,
    meta: INLINE_ERROR_META,
  });
}

export function liveSessionQuery(sessionId: string) {
  return queryOptions({
    queryKey: qk.liveSessions.detail(sessionId),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/live-sessions/{session_id}", {
          params: { path: { session_id: sessionId } },
          signal,
        }),
      ),
    refetchInterval: (query) =>
      query.state.data?.status === "open" ? LIVE_SESSION_POLL_MS : false,
    meta: INLINE_ERROR_META,
  });
}
