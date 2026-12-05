"use client";

import { useQuery } from "@tanstack/react-query";
import { CircleCheck, CircleDashed } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { targetSetupQuery } from "../queries";

export function SetupChecklist({ targetId }: { targetId: string }) {
  const setup = useQuery(targetSetupQuery(targetId));
  if (setup.data === undefined) {
    return null;
  }
  const { items, in_flight: inFlight, complete } = setup.data;
  const pending = inFlight.filter((item) => item.count > 0);
  if (complete && pending.length === 0) {
    return null;
  }

  return (
    <Card data-slot="setup-checklist">
      <CardHeader>
        <CardTitle>{complete ? "Work in flight" : "Set this target up"}</CardTitle>
        <CardDescription>
          {complete
            ? "Setup is done. This is what is still open."
            : "Four steps from a new target to a first run."}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ol aria-label="Setup steps" className="flex flex-col gap-2">
          {items.map((item) => {
            const Icon = item.done ? CircleCheck : CircleDashed;
            return (
              <li
                key={item.id}
                data-item={item.id}
                data-done={item.done}
                className="flex items-start gap-2 text-sm"
              >
                <Icon
                  aria-hidden="true"
                  className={
                    item.done
                      ? "mt-0.5 size-4 shrink-0"
                      : "mt-0.5 size-4 shrink-0 text-muted-foreground"
                  }
                />
                <span className="min-w-0">
                  <span>{item.title}</span>
                  <span className="sr-only">{item.done ? " (done)" : " (not done)"}</span>
                  <span className="block text-xs text-muted-foreground">{item.detail}</span>
                  {item.done || item.next_step === null ? null : (
                    <span className="block text-xs">{item.next_step}</span>
                  )}
                </span>
              </li>
            );
          })}
        </ol>
        {pending.length === 0 ? null : (
          <ul aria-label="Work in flight" className="flex flex-col gap-1 text-sm">
            {pending.map((item) => (
              <li key={item.id} data-item={item.id}>
                {item.title}: {item.count}
                {item.next_step === null ? null : (
                  <span className="text-xs text-muted-foreground"> {item.next_step}</span>
                )}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
