"use client";

import { useQuery } from "@tanstack/react-query";
import { DateTime } from "@/components/date-time";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { formatPercent } from "@/features/runs/results-format";
import type { TrustBlock as TrustBlockData } from "@/lib/api/types";
import { trustQuery, type TrustScope } from "../queries";

type Row = { label: string; value: string; basis: React.ReactNode };

function rowsOf(trust: TrustBlockData): Row[] {
  const tiers = trust.verdicts_by_tier;
  return [
    {
      label: "Suite power",
      value:
        trust.suite_power === null
          ? "not measured"
          : `${formatPercent(trust.suite_power)} of ${trust.mutants} mutants killed`,
      basis:
        trust.mutation_measured_at === null ? (
          "No mutation run has finished yet."
        ) : (
          <>
            Last mutation run <DateTime value={trust.mutation_measured_at} />.
          </>
        ),
    },
    {
      label: "Judge agreement",
      value:
        trust.judge_agreement === null
          ? "too few labels"
          : `kappa ${trust.judge_agreement.toFixed(2)}`,
      basis: `${trust.judge_labels} human labels behind it.`,
    },
    {
      label: "Verdicts by tier",
      value: `code ${tiers.code}, Laya ${tiers.laya}, judge ${tiers.judge}, human ${tiers.human}`,
      basis: `${trust.uncertain} still uncertain. Uncertain never counts as a pass.`,
    },
    {
      label: "Pass^k",
      value: formatPercent(trust.pass_hat_k),
      basis: "Scenarios whose k attempts all passed.",
    },
    {
      label: "Flaky rate",
      value: formatPercent(trust.flaky_rate),
      basis: "Scenarios with a flaky verdict.",
    },
  ];
}

export function TrustBlock({ scope }: { scope: TrustScope }) {
  const trust = useQuery(trustQuery(scope));
  if (trust.data === undefined) {
    return null;
  }
  return (
    <Card data-slot="trust-block">
      <CardHeader>
        <CardTitle>How far to trust these verdicts</CardTitle>
        <CardDescription>
          What the suite can catch, how well the judge agrees with people and who decided the
          verdicts.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-[max-content_1fr]">
          {rowsOf(trust.data).map((row) => (
            <div key={row.label} className="contents">
              <dt className="font-medium">{row.label}</dt>
              <dd>
                {row.value}
                <span className="block text-xs text-muted-foreground">{row.basis}</span>
              </dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}
