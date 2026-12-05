import { Badge } from "@/components/ui/badge";
import type { LiveSessionClaimStatus, LiveSessionKind, LiveSessionStatus } from "@/lib/api/types";
import { formatDuration } from "@/lib/format-duration";

export const SESSION_STATUS_LABELS = {
  open: "Open",
  finished: "Finished",
  failed: "Failed",
  expired: "Expired",
  capped: "Capped",
} as const satisfies Record<LiveSessionStatus, string>;

const STATUS_VARIANTS = {
  open: "secondary",
  finished: "outline",
  failed: "destructive",
  expired: "ghost",
  capped: "ghost",
} as const satisfies Record<LiveSessionStatus, "secondary" | "outline" | "destructive" | "ghost">;

export const SESSION_KIND_LABELS = {
  browser: "Browser",
  chat: "Chat",
} as const satisfies Record<LiveSessionKind, string>;

export const CLAIM_CHIP_LABELS = {
  confirmed: "Confirmed by replay",
  not_confirmed: "Not confirmed",
  none: "No claim",
} as const satisfies Record<LiveSessionClaimStatus, string>;

const CLAIM_VARIANTS = {
  confirmed: "default",
  not_confirmed: "outline",
  none: "ghost",
} as const satisfies Record<LiveSessionClaimStatus, "default" | "outline" | "ghost">;

export function describeTimeLeft(deadlineAt: string, nowMs: number): string {
  const deadline = Date.parse(deadlineAt);
  if (Number.isNaN(deadline)) {
    return "n/a";
  }
  return deadline <= nowMs ? "Deadline passed" : formatDuration(deadline - nowMs);
}

export function SessionStatusBadge({ status }: { status: LiveSessionStatus }) {
  return (
    <Badge variant={STATUS_VARIANTS[status]} data-session-status={status}>
      {SESSION_STATUS_LABELS[status]}
    </Badge>
  );
}

export function ClaimChip({ claimStatus }: { claimStatus: LiveSessionClaimStatus }) {
  return (
    <Badge variant={CLAIM_VARIANTS[claimStatus]} data-claim-status={claimStatus}>
      {CLAIM_CHIP_LABELS[claimStatus]}
    </Badge>
  );
}
