import { ListChecks } from "lucide-react";
import { Meter } from "@/components/meter";
import { StatusBadge } from "@/components/status/status-badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { CaseMeasure } from "@/lib/api/types";
import { cn } from "@/lib/utils";
import {
  caseColumnsText,
  casesNotShown,
  formatRate,
  measureHeadline,
  meetsThreshold,
  percentOf,
} from "../measure-format";

export type MeasurePanelProps = {
  measure: CaseMeasure;
  className?: string;
};

export type MeasureChipProps = {
  measure: CaseMeasure;
};

export function MeasureChip({ measure }: MeasureChipProps) {
  const meets = meetsThreshold(measure);
  return (
    <StatusBadge
      tone={meets === null ? "hollow" : meets ? "verdict-pass" : "verdict-fail"}
      icon={ListChecks}
      label={`${measure.passed}/${measure.total} (${formatRate(measure.rate)})`}
      data-slot="measure-chip"
      title={measureHeadline(measure)}
    />
  );
}

function ThresholdNote({ measure }: { measure: CaseMeasure }) {
  const meets = meetsThreshold(measure);
  if (measure.min_rate === null || meets === null) {
    return <p className="text-xs text-muted-foreground">No pass threshold is set.</p>;
  }
  return (
    <p className="text-xs text-muted-foreground">
      Threshold {formatRate(measure.min_rate)}.{" "}
      <span className="font-medium text-foreground">
        {meets ? "The rate meets it." : "The rate is below it."}
      </span>
    </p>
  );
}

function RateBar({ measure }: { measure: CaseMeasure }) {
  const meets = meetsThreshold(measure);
  const threshold = measure.min_rate === null ? "no threshold" : formatRate(measure.min_rate);
  return (
    <div className="relative" data-slot="measure-bar">
      <Meter
        value={measure.rate}
        label="Pass rate"
        valueText={`${formatRate(measure.rate)}, threshold ${threshold}`}
        tone={meets === null ? "neutral" : meets ? "pass" : "bad"}
        className="h-3"
      />
      {measure.min_rate === null ? null : (
        <span
          aria-hidden="true"
          data-slot="measure-threshold"
          className="absolute -top-1 -bottom-1 w-0.5 -translate-x-1/2 rounded-full bg-foreground"
          style={{ left: `${percentOf(measure.min_rate)}%` }}
        />
      )}
    </div>
  );
}

function FailingCases({ measure }: { measure: CaseMeasure }) {
  const hidden = casesNotShown(measure);
  if (measure.failing.length === 0 && hidden === 0) {
    return <p className="text-sm text-muted-foreground">No case failed.</p>;
  }
  return (
    <div className="flex flex-col gap-2">
      <h4 className="text-sm font-semibold">Failing cases</h4>
      <Table aria-label="Failing cases">
        <TableHeader>
          <TableRow>
            <TableHead>Index</TableHead>
            <TableHead>Columns</TableHead>
            <TableHead>Reason</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {measure.failing.map((failure) => (
            <TableRow key={failure.index}>
              <TableCell className="align-top tabular-nums">{failure.index}</TableCell>
              <TableCell className="align-top wrap-break-word whitespace-normal">
                <code className="font-mono text-xs">{caseColumnsText(failure)}</code>
              </TableCell>
              <TableCell className="align-top wrap-break-word whitespace-normal">
                {failure.reason}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {hidden === 0 ? null : (
        <p className="text-sm text-muted-foreground">{hidden} more not shown</p>
      )}
    </div>
  );
}

export function MeasurePanel({ measure, className }: MeasurePanelProps) {
  return (
    <section
      aria-label="Measured cases"
      data-slot="measure-panel"
      className={cn("flex flex-col gap-3 rounded-lg border p-3", className)}
    >
      <p className="text-xl font-semibold tabular-nums">{measureHeadline(measure)}</p>
      <RateBar measure={measure} />
      <ThresholdNote measure={measure} />
      <FailingCases measure={measure} />
    </section>
  );
}
