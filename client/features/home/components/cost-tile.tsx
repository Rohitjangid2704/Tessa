"use client";

import { Coins } from "lucide-react";
import { formatUsd } from "@/lib/format-usd";
import { loadStateOf, type DashboardQueryResult } from "../load-state";
import { KpiTile, KpiValue } from "./kpi-tile";

export type CostTileProps = {
  dashboard: DashboardQueryResult;
};

export function CostTile({ dashboard }: CostTileProps) {
  const cost = dashboard.data?.cost_week_usd;
  return (
    <KpiTile title="Cost this week" icon={Coins} load={loadStateOf(dashboard)} data-tile="cost">
      {cost === undefined ? null : (
        <KpiValue value={formatUsd(cost)} detail="Spent by runs this week" />
      )}
    </KpiTile>
  );
}
