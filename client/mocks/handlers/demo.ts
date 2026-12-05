import { http } from "msw";
import { api, jsonResponse, requireUser, type ApiContext } from "./api";

type StepStatus = "pending" | "running" | "done" | "failed";

const STEPS = [
  ["target", "Create the demo target"],
  ["bundle", "Upload the demo bundle"],
  ["environment", "Fill in the environment"],
  ["health", "Check that the app answers"],
  ["oracles", "Approve the reference queries"],
  ["scenarios", "Review the scenarios"],
  ["seed", "Reset the seed data"],
  ["run", "Run the tests"],
  ["finding", "Find the defect"],
] as const;

const NIL_ID = "00000000-0000-4000-8000-000000000000";

// The mock demo is unavailable until a test or a developer turns it on, so the other screens stay as they are.
let available = false;
let progress: number | null = null;

export function resetDemoMock(options: { available: boolean } = { available: false }): void {
  available = options.available;
  progress = null;
}

function body() {
  const finished = progress !== null && progress >= STEPS.length;
  const steps = STEPS.map(([key, title], index) => {
    let status: StepStatus = "pending";
    if (progress !== null) {
      status = index < progress ? "done" : index === progress ? "running" : "pending";
    }
    return { key, title, status, detail: status === "done" ? "ok" : "" };
  });
  return {
    available,
    state: progress === null ? "idle" : finished ? "finished" : "running",
    steps,
    target_id: progress === null ? null : NIL_ID,
    run_id: finished ? NIL_ID : null,
    finding_id: finished ? NIL_ID : null,
    error: null,
  };
}

async function readDemo(context: ApiContext): Promise<Response> {
  await requireUser(context, "viewer");
  const reply = body();
  if (progress !== null && progress < STEPS.length) {
    progress += 1;
  }
  return jsonResponse(reply);
}

async function startDemo(context: ApiContext): Promise<Response> {
  await requireUser(context, "member");
  if (progress === null || progress >= STEPS.length) {
    progress = 0;
  }
  return jsonResponse(body(), { status: 202 });
}

export const demoHandlers = [
  http.get("*/api/v1/demo", api(readDemo)),
  http.post("*/api/v1/demo", api(startDemo)),
];
