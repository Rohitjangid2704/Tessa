"use client";

import { DateTime } from "@/components/date-time";
import { Badge } from "@/components/ui/badge";
import type { Question, QuestionStatus } from "@/lib/api/types";
import { AnswerForm } from "./answer-form";

export const QUESTION_STATUS_LABELS = {
  open: "Open",
  answered: "Answered",
  withdrawn: "Withdrawn",
} as const satisfies Record<QuestionStatus, string>;

const STATUS_VARIANTS = {
  open: "secondary",
  answered: "outline",
  withdrawn: "ghost",
} as const satisfies Record<QuestionStatus, "secondary" | "outline" | "ghost">;

function AnswerSummary({ question }: { question: Question }) {
  const { answer } = question;
  if (answer === null) {
    return null;
  }
  return (
    <div data-slot="question-answer" className="flex flex-col gap-1 border-t pt-3 text-sm">
      {answer.choice === null ? null : (
        <p>
          <span className="text-muted-foreground">Answer: </span>
          <span className="font-medium wrap-break-word">{answer.choice}</span>
        </p>
      )}
      {answer.text === null ? null : (
        <p className="wrap-break-word">
          <span className="text-muted-foreground">
            {answer.choice === null ? "Answer: " : "Written answer: "}
          </span>
          {answer.text}
        </p>
      )}
      <p className="text-xs text-muted-foreground">
        Answered by {answer.answered_by_name} on <DateTime value={answer.answered_at} />
      </p>
    </div>
  );
}

export type QuestionCardProps = {
  question: Question;
  canAnswer: boolean;
};

export function QuestionCard({ question, canAnswer }: QuestionCardProps) {
  return (
    <li
      data-slot="question"
      data-question-id={question.id}
      data-status={question.status}
      className="flex flex-col gap-3 rounded-lg border p-4"
    >
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <Badge variant={STATUS_VARIANTS[question.status]}>
          {QUESTION_STATUS_LABELS[question.status]}
        </Badge>
        <span>
          Feature <code className="font-mono">{question.feature_id}</code>
        </span>
        <span>Round {question.round}</span>
        {question.bundle_version === null ? null : <span>Bundle v{question.bundle_version}</span>}
      </div>
      <p className="text-sm font-medium wrap-break-word">{question.text}</p>
      <p className="text-xs text-muted-foreground">
        {question.asked_by_name === null ? "Asked" : `Asked by ${question.asked_by_name}`} on{" "}
        <DateTime value={question.created_at} />
      </p>
      <AnswerSummary question={question} />
      {canAnswer && question.status === "open" ? <AnswerForm question={question} /> : null}
    </li>
  );
}

export type QuestionsListProps = {
  questions: readonly Question[];
  canAnswer: boolean;
};

export function QuestionsList({ questions, canAnswer }: QuestionsListProps) {
  return (
    <ul aria-label="Questions" data-slot="questions-list" className="flex flex-col gap-3">
      {questions.map((question) => (
        <QuestionCard key={question.id} question={question} canAnswer={canAnswer} />
      ))}
    </ul>
  );
}
