import { GRADING_GROUPS } from "../fixtures/steps-grading";
import { registerAttemptVerdictResolver, registerStepRecordedHook } from "../simulation/extensions";
import { buildCaseMeasure } from "../stage4/case-measure";
import { gradingRunScenarioId } from "../stage4/grading-ids";
import { gradeStep, resolveAttemptVerdict } from "../stage4/grading-rules";
import { mockState } from "../state";

let measuredRunScenarioId: string | null = null;

function caseTableRunScenarioId(): string {
  measuredRunScenarioId ??= gradingRunScenarioId(GRADING_GROUPS.tier0);
  return measuredRunScenarioId;
}

registerStepRecordedHook((context) => {
  const { step } = context;
  const grade = gradeStep(step, mockState.stageTwo.findStep(step.id)?.ok ?? true);
  if (grade === null) {
    return;
  }
  if (grade.probes !== undefined) {
    step.probes = grade.probes;
  }
  if (grade.judge !== undefined) {
    step.judge = grade.judge;
  }
  if (grade.evidence !== undefined) {
    context.updateStep({ evidence: grade.evidence });
  }
  context.updateStep({ verdict: grade.verdict });
  context.emit("step.graded", {
    step_id: step.id,
    run_scenario_id: context.runScenarioId,
    verdict: grade.verdict,
    escalated_to: grade.escalatedTo,
  });
});

registerAttemptVerdictResolver((context) =>
  resolveAttemptVerdict(context.steps, context.defaultVerdict),
);

registerAttemptVerdictResolver((context) =>
  context.defaultVerdict.status === "fail" && context.runScenarioId === caseTableRunScenarioId()
    ? { ...context.defaultVerdict, measure: buildCaseMeasure() }
    : null,
);
