import type { Metadata } from "next";
import PcHealthPage from "@/features/pc-health/pc-health-page";

export const metadata: Metadata = {
  title: "Kesehatan & Monitor PC — MyTools",
  description: "Monitor live CPU/RAM/GPU, pembaca SMART NVMe ala CrystalDiskInfo, kesehatan baterai, dan radar log error SSD Windows.",
};

export default function Page() {
  return <PcHealthPage />;
}
