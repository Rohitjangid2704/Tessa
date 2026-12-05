"use client";

import { useQuery } from "@tanstack/react-query";
import { FileSearch } from "lucide-react";
import Link from "next/link";
import { useId, type ReactNode } from "react";
import { EmptyState } from "@/components/states/empty-state";
import { ErrorState } from "@/components/states/error-state";
import { readRequestId } from "@/components/states/request-id";
import { Skeleton } from "@/components/ui/skeleton";
import { describeApiError } from "@/lib/api/errors";
import type {
  CoverageNumbers,
  TraceabilityCriterion,
  TraceabilityView as TraceabilityData,
} from "@/lib/api/types";
import { targetRoutes } from "@/lib/routes";
import { traceabilityQuery } from "../queries";
import { OriginChip, ScenarioLine } from "./criterion-parts";

function TraceabilitySkeleton() {
  return (
    <div role="status" aria-busy="true" className="flex flex-col gap-4">
      <span className="sr-only">Loading the traceability view</span>
      <Skeleton aria-hidden="true" className="h-16 w-full max-w-3xl" />
      <Skeleton aria-hidden="true" className="h-28 w-full max-w-3xl" />
      <Skeleton aria-hidden="true" className="h-28 w-full max-w-3xl" />
    </div>
  );
}

function CoverageSummary({ coverage }: { coverage: CoverageNumbers }) {
  const total = coverage.cells_total;
  return (
    <ul
      aria-label="Coverage"
      data-slot="coverage-numbers"
      className="grid gap-3 text-sm font-medium sm:grid-cols-2"
    >
      <li className="rounded-lg border p-4">
        {`Cells covered: ${coverage.cells_covered} of ${total}`}
        <span className="block text-xs font-normal text-muted-foreground">
          Cells with at least one accepted scenario.
        </span>
      </li>
      <li className="rounded-lg border p-4">
        {`Cells covered by a scenario that proves a criterion: ${coverage.cells_proving_criteria} of ${total}`}
        <span className="block text-xs font-normal text-muted-foreground">
          Scenarios written from the code do not count here.
        </span>
      </li>
    </ul>
  );
}

function CriterionCard({ criterion }: { criterion: TraceabilityCriterion }) {
  return (
    <li
      data-slot="criterion"
      data-criterion-id={criterion.id}
      className="flex flex-col gap-3 rounded-lg border p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        <code className="font-mono text-sm font-medium">{criterion.id}</code>
        <OriginChip origin={criterion.origin} />
        <span className="text-xs text-muted-foreground">
          Feature <code className="font-mono">{criterion.feature_id}</code>
        </span>
      </div>
      <p className="text-sm wrap-break-word">{criterion.statement}</p>
      {criterion.scenarios.length === 0 ? (
        <p className="text-sm text-muted-foreground">No scenario proves this criterion yet.</p>
      ) : (
        <ul aria-label={`Scenarios that prove ${criterion.id}`} className="flex flex-col gap-2">
          {criterion.scenarios.map((scenario) => (
            <ScenarioLine key={scenario.scenario_id} scenario={scenario} />
          ))}
        </ul>
      )}
    </li>
  );
}

function Section({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h2 id={headingId} className="text-lg font-semibold">
          {title}
        </h2>
        <p className="max-w-2xl text-sm text-muted-foreground">{description}</p>
      </div>
      {children}
    </section>
  );
}

export function TraceabilityBody({ view }: { view: TraceabilityData }) {
  const criteriaById = new Map(view.criteria.map((criterion) => [criterion.id, criterion]));
  return (
    <div data-slot="traceability-view" className="flex max-w-4xl flex-col gap-8">
      <CoverageSummary coverage={view.coverage} />
      <Section
        title="Acceptance criteria"
        description="What the app should do, with the scenarios that prove it and how each one last ran."
      >
        {view.criteria.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            This bundle has no acceptance criteria yet. They come from requirement documents, user
            stories, tickets and answers to questions.
          </p>
        ) : (
          <ul aria-label="Acceptance criteria" className="flex flex-col gap-3">
            {view.criteria.map((criterion) => (
              <CriterionCard key={criterion.id} criterion={criterion} />
            ))}
          </ul>
        )}
      </Section>
      <Section
        title="Criteria with no scenario"
        description="Nothing tests these yet. Ask Claude Code to author a scenario for each."
      >
        {view.criteria_without_scenarios.length === 0 ? (
          <p className="text-sm text-muted-foreground">Every criterion has a scenario.</p>
        ) : (
          <ul aria-label="Criteria with no scenario" className="flex flex-col gap-2 text-sm">
            {view.criteria_without_scenarios.map((id) => (
              <li key={id} className="flex flex-wrap items-baseline gap-2">
                <code className="font-mono font-medium">{id}</code>
                <span className="wrap-break-word">{criteriaById.get(id)?.statement ?? ""}</span>
              </li>
            ))}
          </ul>
        )}
      </Section>
      <Section
        title="Scenarios with no criterion (written from the code)"
        description="These prove that the app does what its code says. They do not check it against a requirement."
      >
        {view.scenarios_without_criteria.length === 0 ? (
          <p className="text-sm text-muted-foreground">Every scenario proves a criterion.</p>
        ) : (
          <ul aria-label="Scenarios with no criterion" className="flex flex-col gap-2">
            {view.scenarios_without_criteria.map((scenario) => (
              <ScenarioLine key={scenario.scenario_id} scenario={scenario} />
            ))}
          </ul>
        )}
      </Section>
    </div>
  );
}

export function TraceabilityView({ targetId }: { targetId: string }) {
  const query = useQuery(traceabilityQuery(targetId));

  if (query.isPending) {
    return <TraceabilitySkeleton />;
  }
  if (query.isError) {
    return (
      <ErrorState
        title="Could not load the traceability view"
        description={describeApiError(query.error)}
        requestId={readRequestId(query.error)}
        onRetry={() => void query.refetch()}
      />
    );
  }
  if (query.data.bundle_id === null) {
    return (
      <EmptyState
        icon={FileSearch}
        title="No bundle yet"
        description="Traceability starts with a bundle. Upload one and the criteria of its features show up here."
        action={
          <Link
            href={targetRoutes.bundles(targetId)}
            className="text-sm underline-offset-4 hover:underline"
          >
            Open the bundles
          </Link>
        }
      />
    );
  }
  return <TraceabilityBody view={query.data} />;
}
