import Link from "next/link";
import { VerdictBadge } from "@/components/status/verdict-badge";
import { Badge } from "@/components/ui/badge";
import { BrokenRequirementChip } from "@/features/scenarios/components/broken-requirement-chip";
import { ScenarioStatusBadge } from "@/features/scenarios/components/scenario-status-badge";
import type { CriterionOrigin, CriterionOriginKind, TraceabilityScenario } from "@/lib/api/types";
import { runRoutes, scenarioRoutes } from "@/lib/routes";

const SHORT_ID_LENGTH = 8;

export const ORIGIN_LABELS = {
  requirement: "Requirement",
  user_story: "User story",
  ticket: "Ticket",
  answer: "Answer",
} as const satisfies Record<CriterionOriginKind, string>;

export function describeOrigin(origin: CriterionOrigin): string {
  const parts: string[] = [ORIGIN_LABELS[origin.kind]];
  if (origin.kind !== "answer" && typeof origin.ref === "string") {
    parts.push(origin.ref);
  }
  if (typeof origin.by === "string") {
    parts.push(`by ${origin.by}`);
  }
  return parts.join(" ");
}

export function OriginChip({ origin }: { origin: CriterionOrigin }) {
  return (
    <Badge variant="outline" data-slot="origin-chip" data-kind={origin.kind}>
      {describeOrigin(origin)}
    </Badge>
  );
}

export function ScenarioLine({ scenario }: { scenario: TraceabilityScenario }) {
  return (
    <li data-slot="traceability-scenario" className="flex flex-wrap items-center gap-2 text-sm">
      <Link
        href={scenarioRoutes.detail(scenario.scenario_id)}
        className="font-medium wrap-break-word underline-offset-4 hover:underline"
      >
        {scenario.title}
      </Link>
      {scenario.key === null ? null : (
        <code className="font-mono text-xs text-muted-foreground">{scenario.key}</code>
      )}
      <ScenarioStatusBadge status={scenario.status} />
      {scenario.broken_requirement ? <BrokenRequirementChip /> : null}
      {scenario.last_verdict === null ? (
        <span className="text-xs text-muted-foreground">Not run yet</span>
      ) : (
        <VerdictBadge verdict={scenario.last_verdict.status} />
      )}
      {scenario.last_run_id === null ? null : (
        <Link
          href={runRoutes.detail(scenario.last_run_id)}
          className="font-mono text-xs underline-offset-4 hover:underline"
        >
          Run {scenario.last_run_id.slice(0, SHORT_ID_LENGTH)}
        </Link>
      )}
    </li>
  );
}
