import type { Metadata } from "next";
import { SessionDetail } from "@/features/live-sessions/components/session-detail";

export const metadata: Metadata = { title: "Session" };

export default async function SessionDetailPage({
  params,
}: PageProps<"/targets/[targetId]/sessions/[sessionId]">) {
  const { targetId, sessionId } = await params;
  return <SessionDetail targetId={targetId} sessionId={sessionId} />;
}
