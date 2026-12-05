import { ShieldCheck } from "lucide-react";
import { DateTime } from "@/components/date-time";
import { StatusBadge } from "@/components/status/status-badge";
import type { Finding } from "@/lib/api/types";
import { safeHttpUrl } from "@/lib/safe-http-url";
import { readVerification, shortCommit } from "../detail-schemas";

export interface VerifiedNoticeProps {
  finding: Finding;
}

export function VerifiedNotice({ finding }: VerifiedNoticeProps) {
  const verification = readVerification(finding);
  if (verification === null) {
    return null;
  }
  const href = safeHttpUrl(verification.url);
  return (
    <div
      data-slot="verified-notice"
      className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-muted/40 px-3 py-2"
    >
      <StatusBadge tone="verdict-pass" label="Verified, not yet resolved" icon={ShieldCheck} />
      <p className="text-sm">
        Verified
        {verification.commit === null ? null : (
          <>
            {" on "}
            <code className="font-mono text-xs">{shortCommit(verification.commit)}</code>
          </>
        )}
        {" at "}
        <DateTime value={verification.at} />
        {verification.host === null ? null : (
          <>
            {" on the preview "}
            {href === null ? (
              verification.host
            ) : (
              <a
                href={href}
                target="_blank"
                rel="noreferrer"
                className="text-primary underline underline-offset-4"
              >
                {verification.host}
              </a>
            )}
          </>
        )}
      </p>
      <p className="basis-full text-xs text-muted-foreground">
        The fix is not resolved until a run on the shared target passes.
      </p>
    </div>
  );
}
