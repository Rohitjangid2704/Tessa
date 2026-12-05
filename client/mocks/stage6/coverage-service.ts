import { annotateCoverageCells } from "../factories/annotations";
import { notFound } from "../factories/errors";
import { resolveBundle } from "../stage2/plan-service";
import type { MockState } from "../state";
import type {
  AdapterKind,
  CellStatus,
  CoverageCell,
  CoverageMap,
  CoverageTotals,
  InterfaceMode,
  Plan,
} from "@/lib/api/types";
import { areaSlug, type CoverageCellState, type CoverageDataset } from "./coverage-data";
import { coverageStore, ensureBaselinePlan } from "./coverage-store";

export interface CoverageQuery {
  targetId: string;
  planId: string | null;
  bundleId: string | null;
  areas: readonly string[] | undefined;
  statuses: readonly CellStatus[] | undefined;
}

const EVERY_ROLE = "all";

function modeAccepts(mode: InterfaceMode, kind: AdapterKind): boolean {
  if (mode === "api_only") {
    return kind !== "browser";
  }
  return mode === "browser_only" ? kind === "browser" : true;
}

function cellsInPlan(dataset: CoverageDataset, plan: Plan): CoverageCellState[] {
  if (plan.is_coverage_baseline) {
    return dataset.cells;
  }
  const { selection } = plan;
  const featureIds = new Set(selection.feature_ids ?? []);
  const areaIds = new Set(selection.area_ids ?? []);
  const roles = selection.roles ?? [];
  const everyFeature = featureIds.size === 0 && areaIds.size === 0;
  const everyRole = roles.length === 0 || roles.includes(EVERY_ROLE);
  return dataset.cells.filter(
    (cell) =>
      (everyFeature || featureIds.has(cell.featureId) || areaIds.has(cell.area)) &&
      (everyRole || roles.includes(cell.role)) &&
      modeAccepts(selection.interface_mode, cell.interfaceKind),
  );
}

function toCoverageCell(cell: CoverageCellState, planId: string): CoverageCell {
  return {
    id: cell.id,
    plan_id: planId,
    feature_id: cell.featureId,
    role: cell.role,
    interface_id: cell.interfaceId,
    family: areaSlug(cell.area),
    status: cell.status,
    scenario_count: cell.scenarioCount,
    last_verdict: cell.lastVerdict,
    reason: cell.reason,
    skip_reason: cell.skipReason,
  };
}

function tally(cells: readonly CoverageCellState[]): CoverageTotals {
  const totals: CoverageTotals = {
    blocked: 0,
    covered: 0,
    empty: 0,
    generated: 0,
    needs_author: 0,
  };
  for (const cell of cells) {
    totals[cell.status] += 1;
  }
  return totals;
}

export function readCoverageMap(state: MockState, query: CoverageQuery): CoverageMap {
  const { stageOne, stageTwo: store } = state;
  const target = stageOne.findTarget(query.targetId);
  if (target === undefined) {
    throw notFound("Target not found");
  }
  const requested = query.planId === null ? undefined : store.findPlan(query.planId);
  if (query.planId !== null && (requested === undefined || requested.target_id !== target.id)) {
    throw notFound("Plan not found");
  }
  const record = resolveBundle(stageOne, target, requested?.bundle_id ?? query.bundleId);
  const dataset = coverageStore.datasetFor(target, record);
  const baseline = ensureBaselinePlan(store, target, record, dataset.cells.length);
  const shown = requested ?? baseline;
  const inPlan = cellsInPlan(dataset, shown);
  const cells = inPlan.filter(
    (cell) =>
      (query.areas === undefined || query.areas.includes(cell.area)) &&
      (query.statuses === undefined || query.statuses.includes(cell.status)),
  );
  const rowIds = new Set(cells.map((cell) => cell.featureId));
  const columnKeys = new Set(cells.map((cell) => `${cell.role}|${cell.interfaceId}`));
  return {
    target_id: target.id,
    plan_id: shown.id,
    bundle_id: record.bundle.id,
    rows: dataset.rows.filter((row) => rowIds.has(row.feature_id)),
    columns: dataset.columns
      .filter((column) => columnKeys.has(`${column.role}|${column.interface_id}`))
      .map((column) => ({ role: column.role, interface_id: column.interface_id })),
    cells: annotateCoverageCells(
      target.id,
      cells.map((cell) => toCoverageCell(cell, shown.id)),
    ),
    totals: tally(cells),
  };
}
