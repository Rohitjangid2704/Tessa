import type { Metadata } from "next";
import { QuestionsView } from "@/features/questions/components/questions-view";

export const metadata: Metadata = { title: "Questions" };

export default async function QuestionsPage({
  params,
}: PageProps<"/targets/[targetId]/questions">) {
  const { targetId } = await params;
  return <QuestionsView targetId={targetId} />;
}
