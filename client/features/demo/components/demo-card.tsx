"use client";

import { useQuery } from "@tanstack/react-query";
import { CircleAlert, CircleCheck, CircleDashed, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { targetOptionsQuery } from "@/features/targets/queries";
import type { DemoStep } from "@/lib/api/types";
import { findingRoutes, runRoutes } from "@/lib/routes";
import { cn } from "@/lib/utils";
import { useStartDemo } from "../mutations";
import { demoQuery } from "../queries";

const STEP_ICONS = {
  pending: CircleDashed,
  running: LoaderCircle,
  done: CircleCheck,
  failed: CircleAlert,
} as const;

function StepRow({ step }: { step: DemoStep }) {
  const Icon = STEP_ICONS[step.status];
  return (
    <li data-step={step.key} data-status={step.status} className="flex items-start gap-2 text-sm">
      <Icon
        aria-hidden="true"
        className={cn(
          "mt-0.5 size-4 shrink-0",
          step.status === "running" && "animate-spin",
          step.status === "failed" && "text-destructive",
          step.status === "pending" && "text-muted-foreground",
        )}
      />
      <span className="min-w-0">
        <span className={step.status === "pending" ? "text-muted-foreground" : undefined}>
          {step.title}
        </span>
        <span className="sr-only"> ({step.status})</span>
        {step.detail === "" ? null : (
          <span className="block text-xs text-muted-foreground">{step.detail}</span>
        )}
      </span>
    </li>
  );
}

export function DemoCard() {
  const demo = useQuery(demoQuery());
  const targets = useQuery(targetOptionsQuery());
  const start = useStartDemo();

  const state = demo.data;
  if (state === undefined || !state.available) {
    return null;
  }
  const idle = state.state === "idle";
  if (idle && (targets.data === undefined || targets.data.length > 0)) {
    return null;
  }
  const running = state.state === "running" || start.isPending;

  return (
    <Card data-slot="demo-card" data-demo-state={state.state}>
      <CardHeader>
        <CardTitle>Try the demo</CardTitle>
        <CardDescription>
          Tessa tests a small hotel assistant with a known defect, step by step, and shows you the
          finding it files. It takes a few minutes and needs nothing from you.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {idle ? null : (
          <ol aria-label="Demo progress" aria-live="polite" className="flex flex-col gap-2">
            {state.steps.map((step) => (
              <StepRow key={step.key} step={step} />
            ))}
          </ol>
        )}
        {state.state === "failed" && state.error !== null ? (
          <p role="alert" className="text-sm text-destructive">
            The demo stopped: {state.error}
          </p>
        ) : null}
        {start.isError ? (
          <p role="alert" className="text-sm text-destructive">
            The demo could not start: {start.error.message}
          </p>
        ) : null}
        <div className="flex flex-wrap gap-2">
          {state.state === "finished" && state.finding_id !== null ? (
            <Link
              href={findingRoutes.detail(state.finding_id)}
              className={buttonVariants({ variant: "default" })}
            >
              Open the finding
            </Link>
          ) : null}
          {state.state === "finished" && state.run_id !== null ? (
            <Link
              href={runRoutes.detail(state.run_id)}
              className={buttonVariants({ variant: "outline" })}
            >
              Open the run
            </Link>
          ) : null}
          {state.state === "idle" || state.state === "failed" ? (
            <Button disabled={running} onClick={() => start.mutate()}>
              {state.state === "failed" ? "Try again" : "Try the demo"}
            </Button>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}
