import Link from "next/link";
import { DateTime } from "@/components/date-time";
import type { LiveSession } from "@/lib/api/types";
import { targetRoutes } from "@/lib/routes";
import { ClaimChip, SESSION_KIND_LABELS, SessionStatusBadge } from "./session-parts";

export function newestFirst(sessions: readonly LiveSession[]): LiveSession[] {
  return [...sessions].sort(
    (left, right) => Date.parse(right.created_at) - Date.parse(left.created_at),
  );
}

export type SessionCardProps = {
  targetId: string;
  session: LiveSession;
};

export function SessionCard({ targetId, session }: SessionCardProps) {
  return (
    <li
      data-slot="live-session"
      data-session-id={session.id}
      data-status={session.status}
      data-claim-status={session.claim_status}
      className="flex flex-col gap-2 rounded-lg border p-4"
    >
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <SessionStatusBadge status={session.status} />
        <ClaimChip claimStatus={session.claim_status} />
        <span>{SESSION_KIND_LABELS[session.kind]}</span>
        <span>
          Role <code className="font-mono">{session.role}</code>
        </span>
      </div>
      <Link
        href={targetRoutes.session(targetId, session.id)}
        className="text-sm font-medium wrap-break-word underline-offset-4 hover:underline"
      >
        {session.goal}
      </Link>
      <p className="text-xs text-muted-foreground">
        {session.actions_used} of {session.max_actions} actions, started{" "}
        <DateTime value={session.created_at} />
      </p>
    </li>
  );
}

export type SessionsListProps = {
  targetId: string;
  sessions: readonly LiveSession[];
};

export function SessionsList({ targetId, sessions }: SessionsListProps) {
  return (
    <ul aria-label="Live sessions" data-slot="sessions-list" className="flex flex-col gap-3">
      {newestFirst(sessions).map((session) => (
        <SessionCard key={session.id} targetId={targetId} session={session} />
      ))}
    </ul>
  );
}
