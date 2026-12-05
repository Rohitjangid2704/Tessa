import { z } from "zod";

const repairedFromSchema = z.object({
  scenario_id: z.string(),
  version: z.number().int().min(1),
  run_id: z.string(),
  step_index: z.number().int().min(0),
  selector: z.string(),
  failure_code: z.string().optional(),
  reason: z.string().nullable().optional(),
});

export type RepairedFrom = z.infer<typeof repairedFromSchema>;

export function repairedFromOf(
  provenance: { readonly [key: string]: unknown } | null | undefined,
): RepairedFrom | null {
  const parsed = repairedFromSchema.safeParse(provenance?.repaired_from);
  return parsed.success ? parsed.data : null;
}

export function repairedItems<
  Item extends { provenance: { readonly [key: string]: unknown } | null },
>(items: readonly Item[], onlyRepaired: boolean | undefined): Item[] {
  return onlyRepaired === true
    ? items.filter((item) => repairedFromOf(item.provenance) !== null)
    : [...items];
}
