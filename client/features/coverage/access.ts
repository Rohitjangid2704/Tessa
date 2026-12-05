export interface CoverageAccess {
  canAuthor: boolean;
}

export const VIEWER_REASON = "Needs the member role. Ask an admin to change your role.";

export function authorBlockedReason(access: CoverageAccess): string | null {
  return access.canAuthor ? null : VIEWER_REASON;
}
