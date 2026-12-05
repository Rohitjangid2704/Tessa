import { http } from "msw";
import { conflict, notFound, validationFailed } from "../factories/errors";
import { QueryReader } from "../factories/pagination";
import { parseJsonObject } from "../factories/validation";
import { stableId } from "../stage2/ids";
import { BodyReader } from "../stage1/body";
import type { Question, QuestionStatus } from "@/lib/api/types";
import { api, jsonResponse, pathParam, requireUser, type ApiContext } from "./api";
import { DEMO_BUNDLE_ID } from "./traceability";

const STATUSES = ["open", "answered", "withdrawn"] as const satisfies readonly QuestionStatus[];
const FREE_TEXT = { required: false, nullable: true, max: 2000 } as const;
const ASKED_BY = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b8e02";
const ANSWERED_BY = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b8e01";

const byTarget = new Map<string, Question[]>();

function seed(targetId: string): Question[] {
  const common = {
    target_id: targetId,
    bundle_id: DEMO_BUNDLE_ID,
    bundle_version: 2,
    round: 1,
    asked_by: ASKED_BY,
    asked_by_name: "Member",
  } as const;
  return [
    {
      ...common,
      id: stableId("question", targetId, "manager-site"),
      feature_id: "reports.read.occupancy_summary",
      text: "May a manager read the occupancy of a site other than their own?",
      options: ["No, their own site only", "Yes, every site"],
      allow_free_answer: true,
      status: "open",
      created_at: "2026-10-02T09:15:00.000Z",
      answer: null,
    },
    {
      ...common,
      id: stableId("question", targetId, "empty-list"),
      feature_id: "guest_requests.flow.request_and_track",
      text: "Is an empty request list a normal state or an error?",
      options: ["A normal state", "An error"],
      allow_free_answer: false,
      status: "answered",
      created_at: "2026-10-01T14:00:00.000Z",
      answer: {
        choice: "A normal state",
        text: null,
        answered_by: ANSWERED_BY,
        answered_by_name: "Admin",
        answered_at: "2026-10-01T16:30:00.000Z",
      },
    },
  ];
}

function questionsOf(targetId: string): Question[] {
  const existing = byTarget.get(targetId);
  if (existing !== undefined) {
    return existing;
  }
  const created = seed(targetId);
  byTarget.set(targetId, created);
  return created;
}

export function resetQuestionsMock(): void {
  byTarget.clear();
}

function invalid(field: string, code: string, message: string) {
  const loc = field === "body" ? ["body"] : ["body", field];
  return validationFailed([{ loc, code, message }]);
}

function requireQuestion(context: ApiContext): Question {
  const questionId = pathParam(context, "question_id");
  for (const items of byTarget.values()) {
    const found = items.find((item) => item.id === questionId);
    if (found !== undefined) {
      return found;
    }
  }
  throw notFound("Question not found");
}

async function listQuestions(context: ApiContext): Promise<Response> {
  await requireUser(context, "viewer");
  const query = new QueryReader(context.url.searchParams);
  const status = query.enumList("status", STATUSES);
  const featureId = query.text("feature_id");
  query.finish();
  const items = questionsOf(pathParam(context, "target_id"))
    .filter((item) => status === undefined || status.includes(item.status))
    .filter((item) => featureId === undefined || item.feature_id === featureId)
    .map((item) => structuredClone(item));
  return jsonResponse({ items, next_cursor: null, total: items.length });
}

async function answerQuestion(context: ApiContext): Promise<Response> {
  const user = await requireUser(context, "member");
  const question = requireQuestion(context);
  const reader = new BodyReader(parseJsonObject(await context.request.text()));
  const choice = reader.string("choice", FREE_TEXT);
  const text = reader.string("text", { ...FREE_TEXT, strip: true });
  if (reader.details.length > 0) {
    throw validationFailed(reader.details);
  }
  const hasChoice = typeof choice === "string" && choice !== "";
  const hasText = typeof text === "string" && text !== "";
  if (!hasChoice && !hasText) {
    throw invalid("body", "missing", "Give a choice or a written answer");
  }
  if (hasChoice && !question.options.includes(choice)) {
    throw invalid("choice", "enum", "The choice is not one of the options");
  }
  if (hasText && !question.allow_free_answer) {
    throw invalid("text", "not_allowed", "This question takes no free answer");
  }
  if (question.status !== "open") {
    throw conflict("conflict", `The question is ${question.status}, not open`);
  }
  question.status = "answered";
  question.answer = {
    choice: hasChoice ? choice : null,
    text: hasText ? text : null,
    answered_by: user.id,
    answered_by_name: user.name,
    answered_at: new Date().toISOString(),
  };
  return jsonResponse(structuredClone(question));
}

async function withdrawQuestion(context: ApiContext): Promise<Response> {
  await requireUser(context, "member");
  const question = requireQuestion(context);
  if (question.status !== "open") {
    throw conflict("conflict", `The question is ${question.status}, not open`);
  }
  question.status = "withdrawn";
  return jsonResponse(structuredClone(question));
}

export const questionHandlers = [
  http.get("*/api/v1/targets/:target_id/questions", api(listQuestions)),
  http.put("*/api/v1/questions/:question_id/answer", api(answerQuestion)),
  http.post("*/api/v1/questions/:question_id/withdraw", api(withdrawQuestion)),
];
