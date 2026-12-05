import { Badge } from "@/components/ui/badge";

export function ShadowChip({ passes }: { passes: number }) {
  return (
    <Badge
      variant="outline"
      data-slot="shadow-chip"
      title={`The scenario runs and reports but does not count for the gate yet. Passes in a row: ${passes}.`}
    >
      Shadow
    </Badge>
  );
}
