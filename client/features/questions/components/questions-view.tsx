"use client";

import { useQuery } from "@tanstack/react-query";
import { MessageCircleQuestion } from "lucide-react";
import { useState, type ReactNode } from "react";
import { EmptyState } from "@/components/states/empty-state";
import { ErrorState } from "@/components/states/error-state";
import { readRequestId } from "@/components/states/request-id";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { describeApiError } from "@/lib/api/errors";
import { useCanDo } from "@/lib/auth/can";
import { QUESTION_FILTERS, filtersOf, questionsQuery, type QuestionFilter } from "../queries";
import { QuestionsList } from "./questions-list";

const FILTER_LABELS = {
  open: "Open",
  answered: "Answered",
  all: "All",
} as const satisfies Record<QuestionFilter, string>;

const NOTHING_ASKED = {
  title: "No questions yet",
  description:
    "Claude Code asks only what the code cannot settle. When it does, the question shows up here.",
};

const EMPTY_TEXT = {
  open: {
    title: "No open questions",
    description: NOTHING_ASKED.description,
  },
  answered: {
    title: "No answered questions yet",
    description: "Answers are kept here, with who gave them and when.",
  },
  all: NOTHING_ASKED,
} as const satisfies Record<QuestionFilter, { title: string; description: string }>;

export function describeCount(shown: number, total: number | null): string {
  const noun = shown === 1 ? "1 question" : `${shown} questions`;
  return total !== null && total > shown ? `${noun}, the first ${shown} of ${total}` : noun;
}

function QuestionsSkeleton() {
  return (
    <div role="status" aria-busy="true" className="flex flex-col gap-3">
      <span className="sr-only">Loading the questions</span>
      <Skeleton aria-hidden="true" className="h-28 w-full max-w-3xl" />
      <Skeleton aria-hidden="true" className="h-28 w-full max-w-3xl" />
    </div>
  );
}

export function QuestionsView({ targetId }: { targetId: string }) {
  const [filter, setFilter] = useState<QuestionFilter>("all");
  const query = useQuery(questionsQuery(targetId, filtersOf(filter)));
  const answerAccess = useCanDo("questions.answer");

  let body: ReactNode;
  if (query.isPending) {
    body = <QuestionsSkeleton />;
  } else if (query.isError) {
    body = (
      <ErrorState
        title="Could not load the questions"
        description={describeApiError(query.error)}
        requestId={readRequestId(query.error)}
        onRetry={() => void query.refetch()}
      />
    );
  } else if (query.data.items.length === 0) {
    body = <EmptyState icon={MessageCircleQuestion} {...EMPTY_TEXT[filter]} />;
  } else {
    const { items, total } = query.data;
    body = (
      <>
        <p role="status" className="text-sm text-muted-foreground">
          {describeCount(items.length, total)}
        </p>
        <QuestionsList questions={items} canAnswer={answerAccess.allowed} />
      </>
    );
  }

  return (
    <div data-slot="questions-view" className="flex max-w-4xl flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="group" aria-label="Filter the questions" className="flex items-center gap-1">
          {QUESTION_FILTERS.map((option) => (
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
        {answerAccess.isPending || answerAccess.allowed ? null : (
          <p className="text-sm text-muted-foreground">
            Viewers can read the questions but cannot answer them.
          </p>
        )}
      </div>
      {body}
    </div>
  );
}
