"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { DateTime } from "@/components/date-time";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { GateDecision, GateItem } from "@/lib/api/types";
import { findingRoutes } from "@/lib/routes";
import { runGateQuery } from "../gate-queries";

type SectionKey = "blocked" | "advisory" | "waived" | "shadowed" | "uncertain";

type Section = { key: SectionKey; title: string; hint: string };

const GATE_SECTIONS: readonly Section[] = [
  { key: "blocked", title: "Blocked", hint: "These make the gate fail." },
  { key: "advisory", title: "Advisory", hint: "The policy only advises on these." },
  { key: "waived", title: "Waived", hint: "Known gaps with a waiver that has not expired." },
  { key: "shadowed", title: "In shadow", hint: "Reported, and not counted yet." },
  { key: "uncertain", title: "Uncertain", hint: "Verdicts that could not be decided." },
];

const STATUS_LABELS: Record<
  GateDecision["status"],
  { label: string; variant: "secondary" | "destructive" | "outline" }
> = {
  pass: { label: "Pass", variant: "secondary" },
  fail: { label: "Fail", variant: "destructive" },
  uncertain: { label: "Uncertain", variant: "outline" },
};

function tagsOf(item: GateItem): string[] {
  return [item.finding_class, item.severity]
    .filter((tag): tag is NonNullable<typeof tag> => tag !== null)
    .map((tag) => tag.replace(/_/g, " "));
}

function ItemRow({ item, waived }: { item: GateItem; waived: boolean }) {
  const tags = tagsOf(item);
  return (
    <li data-slot="gate-item" className="flex flex-col gap-0.5">
      <span className="font-medium">
        {item.finding_id === null ? (
          item.title
        ) : (
          <Link
            href={findingRoutes.detail(item.finding_id)}
            className="underline underline-offset-4"
          >
            {item.title}
          </Link>
        )}
        {tags.length === 0 ? null : (
          <span className="ml-2 text-xs font-normal text-muted-foreground">{tags.join(", ")}</span>
        )}
      </span>
      <span className="text-xs text-muted-foreground">{item.reason}</span>
      {waived ? (
        <span data-slot="gate-waiver" className="text-xs text-muted-foreground">
          Waived until <DateTime value={item.waived_until} fallback="no date" /> by{" "}
          {item.waived_by ?? "unknown"}.
        </span>
      ) : null}
    </li>
  );
}

function SectionList({ section, items }: { section: Section; items: GateItem[] }) {
  if (items.length === 0) {
    return null;
  }
  const headingId = `gate-${section.key}-heading`;
  return (
    <section
      data-slot={`gate-${section.key}`}
      aria-labelledby={headingId}
      className="flex flex-col gap-2"
    >
      <h4 id={headingId} className="text-sm font-semibold">
        {section.title} ({items.length})
        <span className="ml-2 text-xs font-normal text-muted-foreground">{section.hint}</span>
      </h4>
      <ul className="flex flex-col gap-3 text-sm">
        {items.map((item, index) => (
          <ItemRow
            key={`${item.finding_id ?? item.run_scenario_id ?? item.title}-${index}`}
            item={item}
            waived={section.key === "waived"}
          />
        ))}
      </ul>
    </section>
  );
}

export function GateCard({ runId, finished }: { runId: string; finished: boolean }) {
  const gate = useQuery(runGateQuery(runId, finished));
  if (!finished || gate.data === undefined) {
    return null;
  }
  const decision = gate.data;
  const status = STATUS_LABELS[decision.status];
  return (
    <Card data-slot="gate-card" data-status={decision.status}>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          Release gate
          <Badge variant={status.variant} data-slot="gate-status">
            {status.label}
          </Badge>
        </CardTitle>
        <CardDescription data-slot="gate-summary">{decision.summary}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {GATE_SECTIONS.map((section) => (
          <SectionList key={section.key} section={section} items={decision[section.key]} />
        ))}
      </CardContent>
    </Card>
  );
}
