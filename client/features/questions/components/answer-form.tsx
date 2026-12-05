"use client";

import { LoaderCircle } from "lucide-react";
import { useId, useState, type FormEvent } from "react";
import { readRequestId } from "@/components/states/request-id";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import { describeApiError } from "@/lib/api/errors";
import type { Question, QuestionAnswerCreate } from "@/lib/api/types";
import { useAnswerQuestion, useWithdrawQuestion } from "../mutations";

export const OTHER_ANSWER = "other";

export function takesFreeText(question: Question, selected: string | null): boolean {
  if (question.options.length === 0) {
    return true;
  }
  return question.allow_free_answer && selected === OTHER_ANSWER;
}

export function buildAnswer(
  question: Question,
  selected: string | null,
  text: string,
): QuestionAnswerCreate | null {
  if (selected !== null && selected !== OTHER_ANSWER) {
    const choice = question.options[Number(selected)];
    return choice === undefined ? null : { choice };
  }
  const typed = text.trim();
  return takesFreeText(question, selected) && typed !== "" ? { text: typed } : null;
}

export function AnswerForm({ question }: { question: Question }) {
  const baseId = useId();
  const answer = useAnswerQuestion();
  const withdraw = useWithdrawQuestion();
  const [selected, setSelected] = useState<string | null>(null);
  const [text, setText] = useState("");

  const body = buildAnswer(question, selected, text);
  const pending = answer.isPending || withdraw.isPending;
  const error = answer.error ?? withdraw.error;
  const hasOptions = question.options.length > 0;

  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    if (body === null || pending) {
      return;
    }
    withdraw.reset();
    answer.mutate({ questionId: question.id, body });
  }

  function withdrawQuestion(): void {
    answer.reset();
    withdraw.mutate(question.id);
  }

  return (
    <form
      data-slot="answer-form"
      aria-label={`Answer: ${question.text}`}
      onSubmit={submit}
      className="flex flex-col gap-3 border-t pt-3"
      noValidate
    >
      {hasOptions ? (
        <RadioGroup
          value={selected ?? ""}
          onValueChange={setSelected}
          aria-label="Answers to choose from"
          disabled={pending}
        >
          {question.options.map((option, index) => {
            const optionId = `${baseId}-${index}`;
            return (
              <div key={optionId} className="flex items-start gap-2">
                <RadioGroupItem id={optionId} value={String(index)} className="mt-0.5" />
                <Label htmlFor={optionId} className="font-normal">
                  {option}
                </Label>
              </div>
            );
          })}
          {question.allow_free_answer ? (
            <div className="flex items-start gap-2">
              <RadioGroupItem id={`${baseId}-other`} value={OTHER_ANSWER} className="mt-0.5" />
              <Label htmlFor={`${baseId}-other`} className="font-normal">
                Something else
              </Label>
            </div>
          ) : null}
        </RadioGroup>
      ) : null}
      {takesFreeText(question, selected) ? (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`${baseId}-text`}>Your answer</Label>
          <Textarea
            id={`${baseId}-text`}
            value={text}
            rows={3}
            autoComplete="off"
            disabled={pending}
            onChange={(event) => setText(event.target.value)}
          />
        </div>
      ) : null}
      {error === null ? null : (
        <div role="alert" className="flex flex-col gap-1 text-sm text-destructive">
          <p>{describeApiError(error)}</p>
          {readRequestId(error) === null ? null : (
            <p className="font-mono text-xs text-muted-foreground">
              Request ID: {readRequestId(error)}
            </p>
          )}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={body === null || pending} aria-busy={answer.isPending}>
          {answer.isPending ? (
            <LoaderCircle aria-hidden="true" data-icon="inline-start" className="animate-spin" />
          ) : null}
          Send answer
        </Button>
        <Button type="button" variant="outline" disabled={pending} onClick={withdrawQuestion}>
          Withdraw question
        </Button>
      </div>
    </form>
  );
}
