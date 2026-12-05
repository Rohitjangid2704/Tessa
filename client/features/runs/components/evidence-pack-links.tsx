"use client";

import { useMutation } from "@tanstack/react-query";
import { FileJson, Printer } from "lucide-react";
import { toast } from "sonner";
import { readRequestId } from "@/components/states/request-id";
import { Button } from "@/components/ui/button";
import { downloadAuthedFile } from "@/lib/api/download";
import { describeApiError } from "@/lib/api/errors";
import { INLINE_ERROR_META } from "@/lib/api/query-client";
import type { Run } from "@/lib/api/types";
import { isTerminalRunStatus } from "../run-status";

export type EvidencePackFormat = "json" | "html";

export type EvidencePackLinksProps = {
  run: Pick<Run, "id" | "status">;
};

export const EVIDENCE_PACK_ACCEPT: Record<EvidencePackFormat, string> = {
  json: "application/json",
  html: "text/html",
};

export function evidencePackPath(runId: string, format: EvidencePackFormat): string {
  const base = `/api/v1/runs/${encodeURIComponent(runId)}/evidence-pack`;
  return format === "html" ? `${base}.html` : base;
}

export function evidencePackFallbackFilename(runId: string, format: EvidencePackFormat): string {
  return `run-${runId}-evidence-pack.${format}`;
}

export function EvidencePackLinks({ run }: EvidencePackLinksProps) {
  const download = useMutation({
    meta: INLINE_ERROR_META,
    mutationFn: (format: EvidencePackFormat) =>
      downloadAuthedFile(evidencePackPath(run.id, format), {
        accept: EVIDENCE_PACK_ACCEPT[format],
        fallbackFilename: evidencePackFallbackFilename(run.id, format),
      }),
    onSuccess: (file) => {
      toast.success(`Downloaded ${file.filename}`);
    },
    onError: (error) => {
      const requestId = readRequestId(error);
      toast.error("Could not download the evidence pack", {
        description:
          requestId === null
            ? describeApiError(error)
            : `${describeApiError(error)} (request ${requestId})`,
      });
    },
  });
  const ready = isTerminalRunStatus(run.status);

  return (
    <div
      role="group"
      aria-label="Evidence pack"
      data-slot="evidence-pack-links"
      title={ready ? undefined : "The evidence pack is ready when the run finishes"}
      className="inline-flex items-center gap-1"
    >
      <span className="text-sm text-muted-foreground">Evidence pack</span>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={!ready || download.isPending}
        aria-label="Download the evidence pack as JSON"
        onClick={() => download.mutate("json")}
      >
        <FileJson aria-hidden="true" data-icon="inline-start" />
        JSON
      </Button>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={!ready || download.isPending}
        aria-label="Download the printable evidence pack"
        onClick={() => download.mutate("html")}
      >
        <Printer aria-hidden="true" data-icon="inline-start" />
        Printable page
      </Button>
    </div>
  );
}
