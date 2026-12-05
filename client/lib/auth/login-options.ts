import "server-only";
import { getServerEnv } from "@/lib/env.server";
import type { ServerEnv } from "@/lib/env.schema";

export type LoginOptions = {
  passwordEnabled: boolean;
};

export function resolveLoginOptions(
  env: Pick<ServerEnv, "AUTH_PASSWORD_LOGIN_ENABLED">,
): LoginOptions {
  return { passwordEnabled: env.AUTH_PASSWORD_LOGIN_ENABLED };
}

export function getLoginOptions(): LoginOptions {
  return resolveLoginOptions(getServerEnv());
}
