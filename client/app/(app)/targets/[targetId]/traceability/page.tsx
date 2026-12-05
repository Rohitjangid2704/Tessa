import type { Metadata } from "next";
import { TraceabilityView } from "@/features/traceability/components/traceability-view";

export const metadata: Metadata = { title: "Traceability" };

export default async function TraceabilityPage({
  params,
}: PageProps<"/targets/[targetId]/traceability">) {
  const { targetId } = await params;
  return <TraceabilityView targetId={targetId} />;
}
