import type { Metadata } from "next";
import { SessionsView } from "@/features/live-sessions/components/sessions-view";

export const metadata: Metadata = { title: "Sessions" };

export default async function SessionsPage({ params }: PageProps<"/targets/[targetId]/sessions">) {
  const { targetId } = await params;
  return <SessionsView targetId={targetId} />;
}
