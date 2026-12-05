import { useMutation, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import { qk } from "@/lib/api/query-keys";
import { unwrap } from "@/lib/api/unwrap";
import type { Question, QuestionAnswerCreate } from "@/lib/api/types";

export interface AnswerQuestionVariables {
  questionId: string;
  body: QuestionAnswerCreate;
}

function refreshQuestions(queryClient: QueryClient, question: Question): void {
  void queryClient.invalidateQueries({ queryKey: qk.questions(question.target_id) });
}

export function useAnswerQuestion() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: INLINE_ERROR_META,
    mutationFn: ({ questionId, body }: AnswerQuestionVariables) =>
      unwrap(
        api.PUT("/api/v1/questions/{question_id}/answer", {
          params: { path: { question_id: questionId } },
          body,
        }),
      ),
    onSuccess: (question) => refreshQuestions(queryClient, question),
  });
}

export function useWithdrawQuestion() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: INLINE_ERROR_META,
    mutationFn: (questionId: string) =>
      unwrap(
        api.POST("/api/v1/questions/{question_id}/withdraw", {
          params: { path: { question_id: questionId } },
        }),
      ),
    onSuccess: (question) => refreshQuestions(queryClient, question),
  });
}
