"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronsUpDown, Plus } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { useCan } from "@/lib/auth/can";
import { targetRoutes } from "@/lib/routes";
import { useHydrated } from "@/lib/use-hydrated";
import { TargetListbox, type TargetComboboxOption } from "./components/target-combobox";
import { describeTargetOption } from "./components/target-select";
import { TierChip } from "./components/tier-chip";
import { rememberTarget, useCurrentTarget, useSwitchTarget } from "./current-target";
import { isTargetNotFound, targetOptionsQuery, targetQuery } from "./queries";

const NO_IDS: readonly string[] = [];

export function TargetSwitcher() {
  const hydrated = useHydrated();
  const canCreateTarget = useCan("targets.create");
  const { targetId, source } = useCurrentTarget();
  const switchTarget = useSwitchTarget();
  const options = useQuery(targetOptionsQuery());
  const current = useQuery({ ...targetQuery(targetId ?? ""), enabled: targetId !== null });
  const [open, setOpen] = useState(false);

  const staleStoredTarget = source === "stored" && isTargetNotFound(current.error);
  useEffect(() => {
    if (staleStoredTarget) {
      rememberTarget(null);
    }
  }, [staleStoredTarget]);

  if (!hydrated || options.isPending) {
    return <Skeleton aria-hidden="true" className="h-8 w-56 max-w-full" />;
  }
  if (options.data === undefined) {
    return (
      <Button variant="ghost" size="sm" onClick={() => void options.refetch()}>
        Targets unavailable. Retry
      </Button>
    );
  }

  const activeTargetId = staleStoredTarget ? null : targetId;
  const choices: TargetComboboxOption[] = options.data
    .filter((summary) => summary.archived_at == null)
    .map((summary) => ({ id: summary.id, name: summary.name, tier: summary.tier }));
  const detail = current.data;
  if (detail !== undefined && !choices.some((choice) => choice.id === detail.id)) {
    choices.push({
      id: detail.id,
      name: detail.name,
      tier: detail.tier,
      archived: detail.archived_at != null,
    });
  }

  if (choices.length === 0) {
    return canCreateTarget ? (
      <Button asChild variant="outline" size="sm" data-slot="target-switcher-create">
        <Link href={targetRoutes.create()}>
          <Plus aria-hidden="true" data-icon="inline-start" />
          Create a target
        </Link>
      </Button>
    ) : (
      <span data-slot="target-switcher-empty" className="text-sm text-muted-foreground">
        No targets yet
      </span>
    );
  }

  const selected = choices.find((choice) => choice.id === activeTargetId);
  const triggerText =
    selected === undefined
      ? activeTargetId === null
        ? "Select a target"
        : current.isPending
          ? "Loading target"
          : "Unknown target"
      : describeTargetOption(selected);

  function handlePick(pickedId: string): void {
    switchTarget(pickedId);
    setOpen(false);
  }

  return (
    <div data-slot="target-switcher" className="flex min-w-0 items-center gap-2">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            role="combobox"
            aria-label="Current target"
            data-slot="target-switcher-trigger"
            className="w-56 max-w-full justify-between"
          >
            <span className="min-w-0 flex-1 truncate text-left">{triggerText}</span>
            <ChevronsUpDown aria-hidden="true" className="text-muted-foreground" />
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" aria-label="Choose a target" className="w-80 gap-0 p-0">
          <TargetListbox
            options={choices}
            selectedIds={activeTargetId === null ? NO_IDS : [activeTargetId]}
            multiple={false}
            onPick={handlePick}
            label="Targets"
            disabledIds={NO_IDS}
          />
        </PopoverContent>
      </Popover>
      {selected?.tier === "production" ? <TierChip tier="production" /> : null}
    </div>
  );
}
