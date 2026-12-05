import { getBundle, uploadBundle, validateBundle } from "./bundles";
import { bundleWatch } from "./bundle_watch";
import { getCoverage } from "./coverage";
import type { ToolDefinition } from "./define";
import { getEnvironment, runHealthChecks, setEnvironment } from "./environment";
import { addExplanation, getFinding, listFindings, moveFinding } from "./findings";
import { mapChanges } from "./impact";
import { inbox } from "./inbox";
import { issuePrompt } from "./prompts";
import {
  getProposal,
  planFromProposal,
  putProposal,
  refreshMutantItems,
  updateProposalItem,
} from "./proposals";
import {
  finishLiveSession,
  getLiveSession,
  listLiveSessions,
  liveAct,
  liveCheck,
  liveTurn,
  openLiveSession,
} from "./live";
import { listQuestions, postQuestion } from "./questions";
import { listRepairCandidates } from "./repairs";
import { cancelRun, getRun, getStep, runDiff, startRun, waitRun } from "./runs";
import { listScenarios, validateScenario } from "./scenarios";
import { getTarget, listTargets, whoami } from "./session";

export const TOOLS: ToolDefinition[] = [
  whoami,
  listTargets,
  getTarget,
  issuePrompt,
  validateBundle,
  uploadBundle,
  getBundle,
  bundleWatch,
  getEnvironment,
  setEnvironment,
  runHealthChecks,
  startRun,
  waitRun,
  getRun,
  getStep,
  runDiff,
  cancelRun,
  listFindings,
  getFinding,
  addExplanation,
  moveFinding,
  getProposal,
  putProposal,
  updateProposalItem,
  planFromProposal,
  refreshMutantItems,
  getCoverage,
  validateScenario,
  listScenarios,
  mapChanges,
  postQuestion,
  listQuestions,
  inbox,
  openLiveSession,
  liveAct,
  liveTurn,
  liveCheck,
  finishLiveSession,
  getLiveSession,
  listLiveSessions,
  listRepairCandidates,
];
