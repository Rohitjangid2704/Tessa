import { Badge } from "@/components/ui/badge";

export function BrokenRequirementChip() {
  return (
    <Badge
      variant="destructive"
      data-slot="broken-requirement-chip"
      title="The app breaks a requirement this scenario proves. The scenario itself is right."
    >
      Broken requirement
    </Badge>
  );
}
