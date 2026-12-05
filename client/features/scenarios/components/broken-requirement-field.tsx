"use client";

import { useId } from "react";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { REVIEW_NOTE_MAX_LENGTH } from "../schemas";

export type BrokenRequirementFieldProps = {
  criteria: readonly string[];
  checked: boolean;
  note: string;
  disabled: boolean;
  onCheckedChange: (checked: boolean) => void;
  onNoteChange: (note: string) => void;
};

export function BrokenRequirementField({
  criteria,
  checked,
  note,
  disabled,
  onCheckedChange,
  onNoteChange,
}: BrokenRequirementFieldProps) {
  const checkboxId = useId();
  const explanationId = useId();
  const noteId = useId();
  const noteHintId = useId();
  return (
    <div data-slot="broken-requirement-field" className="flex flex-col gap-3 rounded-lg border p-3">
      <div className="flex items-start gap-2">
        <Checkbox
          id={checkboxId}
          checked={checked}
          disabled={disabled}
          aria-describedby={explanationId}
          className="mt-0.5"
          onCheckedChange={(next) => onCheckedChange(next === true)}
        />
        <div className="flex flex-col gap-0.5">
          <Label htmlFor={checkboxId} className="font-medium">
            The app breaks this requirement. Accept it as a broken requirement.
          </Label>
          <p id={explanationId} className="text-xs text-muted-foreground">
            A dry run of this scenario failed, and it proves {criteria.join(", ")}. If the scenario
            is right and the app is wrong, accept it with this mark. It then counts as a failing
            test and opens a finding.
          </p>
        </div>
      </div>
      {checked ? (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={noteId}>What does the app do wrong?</Label>
          <Textarea
            id={noteId}
            value={note}
            rows={3}
            maxLength={REVIEW_NOTE_MAX_LENGTH}
            required
            autoComplete="off"
            disabled={disabled}
            aria-describedby={noteHintId}
            onChange={(event) => onNoteChange(event.target.value)}
          />
          <p id={noteHintId} className="text-xs text-muted-foreground">
            A note is required with this mark.
          </p>
        </div>
      ) : null}
    </div>
  );
}
