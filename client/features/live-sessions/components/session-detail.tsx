"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Check, X } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { DateTime } from "@/components/date-time";
import { ErrorState } from "@/components/states/error-state";
import { readRequestId } from "@/components/states/request-id";
import { Skeleton } from "@/components/ui/skeleton";
import { describeApiError, isApiError } from "@/lib/api/errors";
import type { LiveSession, LiveSessionStep } from "@/lib/api/types";
import { formatUsd } from "@/lib/format-usd";
import { findingRoutes, scenarioRoutes, targetRoutes } from "@/lib/routes";
import { liveSessionQuery, LIVE_SESSION_POLL_MS } from "../queries";
import {
  ClaimChip,
  describeTimeLeft,
  SESSION_KIND_LABELS,
  SESSION_STATUS_LABELS,
  SessionStatusBadge,
} from "./session-parts";

const FINDING_ID_SHORT_LENGTH = 8;

function SessionSkeleton() {
  return (
    <div role="status" aria-busy="true" className="flex flex-col gap-4">
      <span className="sr-only">Loading the session</span>
      <Skeleton aria-hidden="true" className="h-24 w-full max-w-3xl" />
      <Skeleton aria-hidden="true" className="h-32 w-full max-w-3xl" />
    </div>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm wrap-break-word">{children}</dd>
    </div>
  );
}

function SessionHeader({ session, nowMs }: { session: LiveSession; nowMs: number }) {
  const open = session.status === "open";
  return (
    <header data-slot="session-header" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <SessionStatusBadge status={session.status} />
        <span className="text-xs text-muted-foreground">{SESSION_KIND_LABELS[session.kind]}</span>
      </div>
      <h2 className="text-lg font-semibold wrap-break-word">{session.goal}</h2>
      <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Fact label="Role">
          <code className="font-mono">{session.role}</code>
        </Fact>
        <Fact label="Actions">
          {session.actions_used} of {session.max_actions}
        </Fact>
        <Fact label="Time limit">{session.max_minutes} min</Fact>
        {open ? (
          <Fact label="Time left">{describeTimeLeft(session.deadline_at, nowMs)}</Fact>
        ) : (
          <Fact label="Ended">
            <DateTime value={session.finished_at} fallback="Not recorded" />
          </Fact>
        )}
        <Fact label="Cost">
          {formatUsd(session.cost_usd)} of {formatUsd(session.max_cost_usd)}
        </Fact>
        <Fact label="Started">
          <DateTime value={session.created_at} />
        </Fact>
        {session.last_url === null ? null : (
          <Fact label="Last page">
            <code className="font-mono text-xs">{session.last_url}</code>
          </Fact>
        )}
      </dl>
      {open ? (
        <p className="text-xs text-muted-foreground">
          This page refreshes every {LIVE_SESSION_POLL_MS / 1000} seconds while the session is open.
        </p>
      ) : null}
    </header>
  );
}

function ReplayVerdict({ session }: { session: LiveSession }) {
  if (session.claim_status === "confirmed") {
    return (
      <p className="text-sm font-medium">
        Replay confirmed this claim
        {session.finding_id === null ? (
          "."
        ) : (
          <>
            {": "}
            <Link
              href={findingRoutes.detail(session.finding_id)}
              className="underline underline-offset-4"
            >
              finding {session.finding_id.slice(0, FINDING_ID_SHORT_LENGTH)}
            </Link>
          </>
        )}
      </p>
    );
  }
  if (session.claim_status === "not_confirmed") {
    return (
      <p className="text-sm font-medium">
        Replay did not confirm this claim; no finding was filed.
      </p>
    );
  }
  if (session.status === "open") {
    return <p className="text-sm font-medium">No claim yet. The session is still open.</p>;
  }
  if (session.status === "finished") {
    return <p className="text-sm font-medium">No claim made: nothing found.</p>;
  }
  const ending = SESSION_STATUS_LABELS[session.status].toLowerCase();
  return (
    <p className="text-sm font-medium">
      {`No claim was made before the session ended (${ending}).`}
    </p>
  );
}

function ClaimPanel({ session }: { session: LiveSession }) {
  return (
    <section
      aria-label="Claim and replay"
      data-slot="session-claim"
      data-claim-status={session.claim_status}
      className="flex flex-col gap-3 rounded-lg border p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold">Claim</h3>
        <ClaimChip claimStatus={session.claim_status} />
      </div>
      {session.claim === null ? null : (
        <blockquote className="border-l-2 pl-3 text-sm wrap-break-word">{session.claim}</blockquote>
      )}
      <ReplayVerdict session={session} />
      {session.scenario_id === null ? null : (
        <p className="text-sm">
          <Link
            href={scenarioRoutes.detail(session.scenario_id)}
            className="underline underline-offset-4"
          >
            Open the saved scenario
          </Link>
        </p>
      )}
    </section>
  );
}

function StepRow({ step, position }: { step: LiveSessionStep; position: number }) {
  return (
    <li
      data-slot="session-step"
      data-step-index={step.index}
      data-ok={step.ok}
      className="flex items-start gap-3 rounded-lg border p-3 text-sm"
    >
      <span className="w-6 shrink-0 text-right font-mono text-xs text-muted-foreground">
        {position}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block wrap-break-word">{step.summary}</span>
        {step.url === null ? null : (
          <code className="block font-mono text-xs wrap-break-word text-muted-foreground">
            {step.url}
          </code>
        )}
        <span className="block text-xs text-muted-foreground">
          {step.kind === "turn" ? "Turn" : "Action"}, <DateTime value={step.at} />
        </span>
      </span>
      {step.ok ? (
        <Check aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-emerald-600" />
      ) : (
        <X aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-destructive" />
      )}
      <span className="sr-only">{step.ok ? "Succeeded" : "Failed"}</span>
    </li>
  );
}

function StepsList({ steps }: { steps: readonly LiveSessionStep[] }) {
  if (steps.length === 0) {
    return <p className="text-sm text-muted-foreground">No steps recorded yet.</p>;
  }
  const ordered = [...steps].sort((left, right) => left.index - right.index);
  return (
    <ol aria-label="Steps" data-slot="session-steps" className="flex flex-col gap-2">
      {ordered.map((step, position) => (
        <StepRow key={step.index} step={step} position={position + 1} />
      ))}
    </ol>
  );
}

function notFoundState(targetId: string) {
  return (
    <ErrorState
      title="Session not found"
      description="This session does not exist or belongs to another target."
      action={
        <Link href={targetRoutes.sessions(targetId)} className="text-sm underline">
          Back to sessions
        </Link>
      }
    />
  );
}

export function SessionDetail({ targetId, sessionId }: { targetId: string; sessionId: string }) {
  const query = useQuery(liveSessionQuery(sessionId));

  if (query.isPending) {
    return <SessionSkeleton />;
  }
  if (query.isError) {
    if (isApiError(query.error) && query.error.status === 404) {
      return notFoundState(targetId);
    }
    return (
      <ErrorState
        title="Could not load the session"
        description={describeApiError(query.error)}
        requestId={readRequestId(query.error)}
        onRetry={() => void query.refetch()}
      />
    );
  }
  const session = query.data;
  if (session.target_id !== targetId) {
    return notFoundState(targetId);
  }

  return (
    <div data-slot="session-detail" className="flex max-w-4xl flex-col gap-6">
      <Link
        href={targetRoutes.sessions(targetId)}
        className="inline-flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft aria-hidden="true" className="size-4" />
        Back to sessions
      </Link>
      <SessionHeader session={session} nowMs={query.dataUpdatedAt} />
      <ClaimPanel session={session} />
      <section aria-labelledby="session-steps-heading" className="flex flex-col gap-3">
        <h3 id="session-steps-heading" className="text-sm font-semibold">
          Steps ({session.steps.length})
        </h3>
        <StepsList steps={session.steps} />
      </section>
    </div>
  );
}
