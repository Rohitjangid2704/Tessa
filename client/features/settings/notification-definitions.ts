import type { SecretName } from "@/lib/api/types";
import { SECRET_DEFINITIONS, type SecretDefinition, type ServiceDefinition } from "./schemas";

export const NOTIFICATION_SECRET_NAMES = [
  "slack_webhook_url",
] as const satisfies readonly SecretName[];

export const NOTIFICATION_SECRET_DEFINITIONS: readonly SecretDefinition[] =
  SECRET_DEFINITIONS.filter((definition) =>
    NOTIFICATION_SECRET_NAMES.some((name) => name === definition.name),
  );

export const NOTIFICATION_SERVICE_DEFINITIONS: readonly ServiceDefinition[] = [
  {
    service: "slack",
    label: "Slack",
    description: "Checks the stored webhook and reports whether Slack answers.",
  },
];
