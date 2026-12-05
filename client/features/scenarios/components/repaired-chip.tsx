import { Badge } from "@/components/ui/badge";

export function RepairedChip() {
  return (
    <Badge
      variant="outline"
      data-slot="repaired-chip"
      title="A step of this scenario failed because its element was missing. Tessa repaired the locator and sent this version to review."
    >
      Repaired
    </Badge>
  );
}
