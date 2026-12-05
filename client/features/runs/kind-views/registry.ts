import type { ComponentType } from "react";
import type { RunKind } from "@/lib/api/types";
import { DefaultView } from "./default-view";
import { MutationView } from "./mutation-view";
import { SeedView } from "./seed-view";
import { SuiteView } from "./suite-view";

export type RunKindViewProps = { runId: string };

export type RunKindView = ComponentType<RunKindViewProps>;

export const RUN_KIND_VIEWS: Readonly<Partial<Record<RunKind, RunKindView>>> = {
  suite: SuiteView,
  seed: SeedView,
  mutation: MutationView,
};

export const FALLBACK_RUN_KIND_VIEW: RunKindView = DefaultView;

export function hasRunKindView(kind: RunKind): boolean {
  return RUN_KIND_VIEWS[kind] !== undefined;
}
