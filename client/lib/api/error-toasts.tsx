import { toast } from "sonner";
import type { ApiError } from "./errors";

export const ROLE_REQUIRED_TOAST_ID = "api-error-role-required";

export function describeRoleRequired(error: ApiError): string {
  const role = error.requiredRole;
  return role === null
    ? "This action needs a higher role than yours."
    : `This action needs the ${role} role.`;
}

export function toastRoleRequired(error: ApiError): void {
  const requestSuffix = error.requestId ? ` (request ${error.requestId})` : "";
  toast.error("Not allowed with your role", {
    id: ROLE_REQUIRED_TOAST_ID,
    description: `${describeRoleRequired(error)} Your role was checked again.${requestSuffix}`,
  });
}
