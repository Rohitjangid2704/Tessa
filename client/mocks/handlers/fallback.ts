import { http, matchRequestUrl, type HttpHandler } from "msw";
import { methodNotAllowed, notFound } from "../factories/errors";
import { api } from "./api";

interface Candidate {
  literals: number;
  method: string;
}

function countLiterals(path: string | RegExp): number {
  if (typeof path !== "string") {
    return 0;
  }
  return path.split("/").filter((segment) => segment !== "" && !/^[:*]/.test(segment)).length;
}

function allowedMethods(handlers: readonly HttpHandler[], url: URL): string[] {
  const candidates = handlers.flatMap((handler): Candidate[] => {
    const { path, method } = handler.info;
    if (typeof path === "function" || !matchRequestUrl(url, path).matches) {
      return [];
    }
    return [{ literals: countLiterals(path), method: String(method).toUpperCase() }];
  });
  const mostSpecific = Math.max(...candidates.map(({ literals }) => literals));
  const methods = candidates
    .filter(({ literals }) => literals === mostSpecific)
    .map(({ method }) => method);
  return [...new Set(methods)];
}

export function createFallbackHandlers(registered: readonly HttpHandler[]): HttpHandler[] {
  return [
    http.all(
      "*",
      api(({ url }) => {
        const allowed = allowedMethods(registered, url);
        if (allowed.length > 0) {
          throw methodNotAllowed(allowed);
        }
        throw notFound("Not Found");
      }),
    ),
  ];
}
