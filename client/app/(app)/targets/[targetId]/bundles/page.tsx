import type { Metadata } from "next";
import { BundleIntake } from "@/features/bundles/components/bundle-intake";

export const metadata: Metadata = { title: "Bundles" };

export default async function BundlesPage({ params }: PageProps<"/targets/[targetId]/bundles">) {
  const { targetId } = await params;
  return (
    <div className="flex flex-col gap-10">
      <BundleIntake targetId={targetId} />
    </div>
  );
}
