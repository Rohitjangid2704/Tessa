import type { Scenario } from "@/lib/api/types";
import { describeSource } from "../source";

export function ScenarioSource({ parsed }: { parsed: Scenario["parsed"] }) {
  return <span data-slot="scenario-source">{describeSource(parsed)}</span>;
}
