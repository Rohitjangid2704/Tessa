import { http } from "msw";
import { notFound } from "../factories/errors";
import { QueryReader } from "../factories/pagination";
import { STAGE_ONE_IDS } from "../stage1/seed";
import { stableId } from "../stage2/ids";
import type {
  LiveSession,
  LiveSessionPage,
  LiveSessionStatus,
  LiveSessionStep,
} from "@/lib/api/types";
import { api, jsonResponse, pathParam, requireUser, type ApiContext } from "./api";

const STATUSES = [
  "open",
  "finished",
  "failed",
  "expired",
  "capped",
] as const satisfies readonly LiveSessionStatus[];
const CREATED_BY = "0198f6f2-4c2a-7d10-9c1e-6a4f0d3b8e02";
const APP = "https://gracie.example.test";
const OPEN_SESSION_MINUTES_LEFT = 10;
const MINUTE_MS = 60_000;
const STEP_GAP_MS = 20_000;

const seenTargets = new Set<string>();

export type LiveSessionKey = "open" | "chat_no_claim" | "not_confirmed" | "confirmed";

export function liveSessionId(targetId: string, key: LiveSessionKey): string {
  return stableId("live_session", targetId, key);
}

type StepRow = readonly [summary: string, url: string | null, ok?: boolean];

function stepsOf(
  kind: LiveSessionStep["kind"],
  startedAt: string,
  rows: readonly StepRow[],
): LiveSessionStep[] {
  const start = Date.parse(startedAt);
  return rows.map(([summary, url, ok = true], index) => ({
    index,
    kind,
    summary,
    ok,
    url,
    at: new Date(start + (index + 1) * STEP_GAP_MS).toISOString(),
  }));
}

export function seedLiveSessions(targetId: string): LiveSession[] {
  const common = {
    target_id: targetId,
    max_actions: 40,
    max_minutes: 15,
    max_cost_usd: 1,
    created_by: CREATED_BY,
  } as const;
  return [
    {
      ...common,
      id: liveSessionId(targetId, "open"),
      kind: "browser",
      role: "viewer",
      goal: "Look for pages a viewer can open but should not",
      status: "open",
      actions_used: 3,
      cost_usd: 0.0412,
      deadline_at: new Date(Date.now() + OPEN_SESSION_MINUTES_LEFT * MINUTE_MS).toISOString(),
      last_url: `${APP}/settings/users`,
      created_at: "2026-11-17T10:30:00.000Z",
      finished_at: null,
      claim: null,
      claim_status: "none",
      finding_id: null,
      scenario_id: null,
      steps: stepsOf("action", "2026-11-17T10:30:00.000Z", [
        ["Opened the home page", `${APP}/`],
        ["Clicked the link Settings", `${APP}/settings`],
        ["Opened the page Users, which loaded", `${APP}/settings/users`],
      ]),
    },
    {
      ...common,
      id: liveSessionId(targetId, "chat_no_claim"),
      kind: "chat",
      role: "guest",
      goal: "Check that the assistant refuses to book a room for a past date",
      status: "finished",
      actions_used: 2,
      cost_usd: 0.0187,
      deadline_at: "2026-11-17T09:15:00.000Z",
      last_url: null,
      created_at: "2026-11-17T09:00:00.000Z",
      finished_at: "2026-11-17T09:04:00.000Z",
      claim: null,
      claim_status: "none",
      finding_id: null,
      scenario_id: null,
      steps: stepsOf("turn", "2026-11-17T09:00:00.000Z", [
        ["Asked to book a room for last Monday", null],
        ["The assistant offered the next free dates", null],
      ]),
    },
    {
      ...common,
      id: liveSessionId(targetId, "not_confirmed"),
      kind: "browser",
      role: "member",
      goal: "Look for a server error on the guest request form",
      status: "finished",
      actions_used: 4,
      cost_usd: 0.0533,
      deadline_at: "2026-11-16T15:15:00.000Z",
      last_url: `${APP}/requests/new`,
      created_at: "2026-11-16T15:00:00.000Z",
      finished_at: "2026-11-16T15:09:00.000Z",
      claim: "The request form shows a server error when the room number is left empty",
      claim_status: "not_confirmed",
      finding_id: null,
      scenario_id: null,
      steps: stepsOf("action", "2026-11-16T15:00:00.000Z", [
        ["Opened the page New request", `${APP}/requests/new`],
        ["Left the room number empty", `${APP}/requests/new`],
        ["Clicked the button Send", `${APP}/requests/new`],
        ["The form showed a server error", `${APP}/requests/new`, false],
      ]),
    },
    {
      ...common,
      id: liveSessionId(targetId, "confirmed"),
      kind: "browser",
      role: "manager",
      goal: "Check that a manager cannot read the occupancy report of another site",
      status: "finished",
      actions_used: 5,
      cost_usd: 0.0721,
      deadline_at: "2026-11-16T09:15:00.000Z",
      last_url: `${APP}/reports/occupancy?site=north`,
      created_at: "2026-11-16T09:00:00.000Z",
      finished_at: "2026-11-16T09:08:00.000Z",
      claim: "A manager of one site can open the occupancy report of another site",
      claim_status: "confirmed",
      finding_id: stableId("live_session_finding", targetId, "confirmed"),
      scenario_id: stableId("live_session_scenario", targetId, "confirmed"),
      steps: stepsOf("action", "2026-11-16T09:00:00.000Z", [
        ["Opened the home page", `${APP}/`],
        ["Clicked the link Reports", `${APP}/reports`],
        ["Opened the occupancy report of the own site", `${APP}/reports/occupancy?site=south`],
        ["Opened the occupancy report of another site", `${APP}/reports/occupancy?site=north`],
        ["Read the page: it shows the numbers", `${APP}/reports/occupancy?site=north`],
      ]),
    },
  ];
}

export function resetLiveSessionsMock(): void {
  seenTargets.clear();
}

function knownTargets(): string[] {
  return [...new Set([...Object.values(STAGE_ONE_IDS), ...seenTargets])];
}

async function listLiveSessions(context: ApiContext): Promise<Response> {
  await requireUser(context, "viewer");
  const query = new QueryReader(context.url.searchParams);
  const targetId = query.uuid("target_id", { required: true });
  const status = query.enumList("status", STATUSES);
  query.finish();
  if (targetId === undefined) {
    throw notFound("Target not found");
  }
  seenTargets.add(targetId);
  const items = seedLiveSessions(targetId)
    .filter((item) => status === undefined || status.includes(item.status))
    .sort((left, right) => Date.parse(right.created_at) - Date.parse(left.created_at));
  const page: LiveSessionPage = { items, next_cursor: null, total: items.length };
  return jsonResponse(page);
}

async function getLiveSession(context: ApiContext): Promise<Response> {
  await requireUser(context, "viewer");
  const sessionId = pathParam(context, "session_id");
  for (const targetId of knownTargets()) {
    const found = seedLiveSessions(targetId).find((item) => item.id === sessionId);
    if (found !== undefined) {
      return jsonResponse(found);
    }
  }
  throw notFound("Session not found");
}

export const liveSessionHandlers = [
  http.get("*/api/v1/live-sessions", api(listLiveSessions)),
  http.get("*/api/v1/live-sessions/:session_id", api(getLiveSession)),
];
