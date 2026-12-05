import type { UserRole } from "./schemas";

export const PERMISSIONS = {
  "system.hello_run": "member",

  "targets.create": "member",
  "targets.create_production": "admin",
  "targets.update": "member",
  "targets.allow_production": "admin",
  "targets.archive": "admin",
  "targets.rotate_token": "member",

  "prompts.issue": "member",

  "bundles.upload": "member",

  "environment.write": "member",
  "environment.health_check": "member",

  "plans.save": "member",
  "plans.delete": "member",

  "runs.start": "member",
  "runs.cancel": "member",

  "scenarios.create": "member",
  "scenarios.edit": "member",
  "scenarios.set_status": "member",
  "scenarios.review": "member",

  "seeds.verify": "member",
  "seeds.reset": "member",

  "oracle.run": "member",
  "oracle.approve": "member",

  "labels.create": "member",
  "labels.delete": "member",

  "findings.update": "member",
  "findings.explain": "member",
  "findings.promote": "member",

  "mutants.write": "member",
  "mutation.run": "member",

  "schedules.write": "member",
  "schedules.run_now": "member",

  "settings.write": "admin",
  "settings.secrets": "admin",
  "settings.test_service": "admin",

  "users.manage": "admin",
  "retention.write": "admin",

  "tokens.manage_own": "viewer",
  "agent_sessions.read": "viewer",
  "audit.read": "admin",
  "proposals.select": "member",
  "proposals.put": "member",
  "questions.answer": "member",
} as const satisfies Record<string, UserRole>;

export type PermissionMap = typeof PERMISSIONS;

export type PermissionId = keyof PermissionMap;

export const PERMISSION_IDS: readonly PermissionId[] = Object.keys(PERMISSIONS) as PermissionId[];

export function isPermissionId(value: string): value is PermissionId {
  return (PERMISSION_IDS as readonly string[]).includes(value);
}

export function requiredRoleFor(action: PermissionId): UserRole {
  return PERMISSIONS[action];
}

export function requirementText(role: UserRole): string {
  return `Requires ${role}`;
}

export function permissionsRequiring(role: UserRole): readonly PermissionId[] {
  return PERMISSION_IDS.filter((action) => PERMISSIONS[action] === role);
}
