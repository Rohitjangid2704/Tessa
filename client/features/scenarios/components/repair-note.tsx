import Link from "next/link";
import { runRoutes } from "@/lib/routes";
import type { RepairedFrom } from "../repair";

const SHORT_ID_LENGTH = 8;

export function RepairNote({ repair }: { repair: RepairedFrom }) {
  return (
    <section
      aria-label="Repair"
      data-slot="repair-note"
      className="flex flex-col gap-2 rounded-lg border px-3 py-2 text-sm"
    >
      <p>
        A step of version {repair.version} failed because its element was missing. This version
        changes the locator only. A person must read the change and accept it.
      </p>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <dt className="text-xs text-muted-foreground">Old locator</dt>
          <dd>
            <code className="font-mono text-xs wrap-break-word">{repair.selector}</code>
          </dd>
        </div>
        <div className="flex min-w-0 flex-col gap-0.5">
          <dt className="text-xs text-muted-foreground">Failed at</dt>
          <dd>
            Step {repair.step_index + 1} of{" "}
            <Link
              href={runRoutes.detail(repair.run_id)}
              className="underline-offset-4 hover:underline"
            >
              run {repair.run_id.slice(0, SHORT_ID_LENGTH)}
            </Link>
          </dd>
        </div>
        {repair.reason === null || repair.reason === undefined ? null : (
          <div className="flex min-w-0 flex-col gap-0.5 sm:col-span-2">
            <dt className="text-xs text-muted-foreground">Reason the run gave</dt>
            <dd className="wrap-break-word">{repair.reason}</dd>
          </div>
        )}
      </dl>
    </section>
  );
}
