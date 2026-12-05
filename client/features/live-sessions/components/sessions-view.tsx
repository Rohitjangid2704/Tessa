"use client";

import { useQuery } from "@tanstack/react-query";
import { Compass } from "lucide-react";
import { useState, type ReactNode } from "react";
import { EmptyState } from "@/components/states/empty-state";
import { ErrorState } from "@/components/states/error-state";
import { readRequestId } from "@/components/states/request-id";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { describeApiError } from "@/lib/api/errors";
import { SESSION_FILTERS, filtersOf, liveSessionsQuery, type SessionFilter } from "../queries";
import { SessionsList } from "./sessions-list";

const FILTER_LABELS = {
  open: "Open",
  finished: "Finished",
  all: "All",
} as const satisfies Record<SessionFilter, string>;

const NOTHING_YET = {
  title: "No live sessions yet",
  description:
    "A live session starts in Claude Code, when it explores the running app or plays a conversation. It shows up here while it runs.",
};

const EMPTY_TEXT = {
  open: {
    title: "No open sessions",
    description: NOTHING_YET.description,
  },
  finished: {
    title: "No finished sessions yet",
    description: "A finished session keeps its claim and the replay result here.",
  },
  all: NOTHING_YET,
} as const satisfies Record<SessionFilter, { title: string; description: string }>;

export function describeCount(shown: number, total: number | null): string {
  const noun = shown === 1 ? "1 session" : `${shown} sessions`;
  return total !== null && total > shown ? `${noun}, the first ${shown} of ${total}` : noun;
}

function SessionsSkeleton() {
  return (
    <div role="status" aria-busy="true" className="flex flex-col gap-3">
      <span className="sr-only">Loading the sessions</span>
      <Skeleton aria-hidden="true" className="h-24 w-full max-w-3xl" />
      <Skeleton aria-hidden="true" className="h-24 w-full max-w-3xl" />
    </div>
  );
}

export function SessionsView({ targetId }: { targetId: string }) {
  const [filter, setFilter] = useState<SessionFilter>("all");
  const query = useQuery(liveSessionsQuery(targetId, filtersOf(filter)));

  let body: ReactNode;
  if (query.isPending) {
    body = <SessionsSkeleton />;
  } else if (query.isError) {
    body = (
      <ErrorState
        title="Could not load the sessions"
        description={describeApiError(query.error)}
        requestId={readRequestId(query.error)}
        onRetry={() => void query.refetch()}
      />
    );
  } else if (query.data.items.length === 0) {
    body = <EmptyState icon={Compass} {...EMPTY_TEXT[filter]} />;
  } else {
    const { items, total } = query.data;
    body = (
      <>
        <p role="status" className="text-sm text-muted-foreground">
          {describeCount(items.length, total)}
        </p>
        <SessionsList targetId={targetId} sessions={items} />
      </>
    );
  }

  return (
    <div data-slot="sessions-view" className="flex max-w-4xl flex-col gap-4">
      <div role="group" aria-label="Filter the sessions" className="flex items-center gap-1">
        {SESSION_FILTERS.map((option) => (
          <Button
            key={option}
            type="button"
            size="sm"
            variant={option === filter ? "default" : "outline"}
            aria-pressed={option === filter}
            onClick={() => setFilter(option)}
          >
            {FILTER_LABELS[option]}
          </Button>
        ))}
      </div>
      {body}
    </div>
  );
}
