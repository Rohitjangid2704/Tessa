import "../stage2/seed";
import { artifactHandlers } from "./artifacts";
import { agentSessionHandlers } from "./agent-sessions";
import { auditEventHandlers } from "./audit-events";
import { authHandlers } from "./auth";
import { authorPromptHandlers } from "./author-prompt";
import { bundleHandlers } from "./bundles";
import { bundleValidateHandlers } from "./bundle-validate";
import { calibrationHandlers } from "./calibration";
import { catalogHandlers } from "./catalog";
import { coverageControlHandlers } from "./coverage-control";
import { coverageHandlers } from "./coverage";
import { dashboardHandlers } from "./dashboard";
import { demoHandlers } from "./demo";
import { trustHandlers } from "./trust";
import { environmentHandlers } from "./environment";
import { findingDetailHandlers } from "./finding-detail";
import { findingHandlers } from "./findings";
import { gateHandlers } from "./gate";
import { frameRunHandlers } from "./frame-runs";
import { invariantHandlers } from "./invariants";
import { labelHandlers } from "./labels";
import { limitsHandlers } from "./limits";
import { liveSessionHandlers } from "./live-sessions";
import { mockControlHandlers } from "./mock-control";
import { mutationHandlers } from "./mutation";
import { mutationPromptHandlers } from "./mutation-prompt";
import { notificationHandlers } from "./notifications";
import { oracleHandlers } from "./oracle";
import { personalTokenHandlers } from "./personal-tokens";
import { planHandlers } from "./plans";
import { probeHandlers } from "./probes";
import { promptHandlers } from "./prompts";
import { proposalHandlers } from "./proposals";
import { questionHandlers } from "./questions";
import { reportHandlers } from "./report";
import { runStatsHandlers } from "./run-stats";
import { runHandlers } from "./runs";
import { scenarioEditHandlers } from "./scenario-edit";
import { scenarioHandlers } from "./scenarios";
import { scheduleControlHandlers } from "./schedules-control";
import { scheduleHandlers } from "./schedules";
import { schemaHandlers } from "./schemas";
import { seedHandlers } from "./seeds";
import { settingsHandlers } from "./settings";
import { stageFiveControlHandlers } from "./stage5-control";
import { stageEightControlHandlers } from "./stage8-control";
import { stageFourControlHandlers } from "./stage4-control";
import { stageOneControlHandlers } from "./stage1-control";
import { stageElevenControlHandlers } from "./stage11-control";
import { stageTenControlHandlers } from "./stage10-control";
import { stageThreeControlHandlers } from "./stage3-control";
import { stageTwoControlHandlers } from "./stage2-control";
import { stepHandlers } from "./steps";
import { systemHandlers } from "./system";
import { targetHandlers } from "./targets";
import { traceabilityHandlers } from "./traceability";
import { trendHandlers } from "./trends";
import { retentionHandlers } from "./retention";
import { userHandlers } from "./users";
import { rbacControlHandlers } from "./rbac-control";

export const handlers = [
  ...environmentHandlers,
  ...targetHandlers,
  ...limitsHandlers,
  ...demoHandlers,
  ...trustHandlers,
  ...findingDetailHandlers,
  ...authorPromptHandlers,
  ...mutationPromptHandlers,
  ...promptHandlers,
  ...bundleHandlers,
  ...catalogHandlers,
  ...systemHandlers,
  ...schemaHandlers,
  ...authHandlers,
  ...runHandlers,
  ...planHandlers,
  ...scenarioHandlers,
  ...scenarioEditHandlers,
  ...stepHandlers,
  ...artifactHandlers,
  ...mockControlHandlers,
  ...stageOneControlHandlers,
  ...stageTwoControlHandlers,
  ...oracleHandlers,
  ...seedHandlers,
  ...stageThreeControlHandlers,
  ...probeHandlers,
  ...labelHandlers,
  ...settingsHandlers,
  ...stageFourControlHandlers,
  ...findingHandlers,
  ...stageFiveControlHandlers,
  ...coverageHandlers,
  ...coverageControlHandlers,
  ...invariantHandlers,
  ...runStatsHandlers,
  ...trendHandlers,
  ...scheduleHandlers,
  ...scheduleControlHandlers,
  ...dashboardHandlers,
  ...calibrationHandlers,
  ...notificationHandlers,
  ...reportHandlers,
  ...stageEightControlHandlers,
  ...frameRunHandlers,
  ...mutationHandlers,
  ...stageTenControlHandlers,
  ...userHandlers,
  ...retentionHandlers,
  ...rbacControlHandlers,
  ...personalTokenHandlers,
  ...bundleValidateHandlers,
  ...agentSessionHandlers,
  ...auditEventHandlers,
  ...proposalHandlers,
  ...traceabilityHandlers,
  ...questionHandlers,
  ...liveSessionHandlers,
  ...gateHandlers,
  ...stageElevenControlHandlers,
];

export { mockState } from "../state";
