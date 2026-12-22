import type { Metadata } from "next";
import { DM_Sans, JetBrains_Mono, Plus_Jakarta_Sans } from "next/font/google";
import { JobActivityCenter } from "@/components/job-activity-center";
import "./globals.css";

const displayFont = Plus_Jakarta_Sans({
  subsets: ["latin"],
  weight: ["500", "600", "700", "800"],
  variable: "--font-display",
  display: "swap",
});

const bodyFont = DM_Sans({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-sans",
  display: "swap",
});

const monoFont = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "MyTools — Studio Lokal",
  description: "Studio lokal untuk mengolah foto, video, dokumen PDF, transkrip, dan riset data.",
  icons: {
    icon: [
      { url: "/icon-48.png?v=4", type: "image/png", sizes: "48x48" },
      { url: "/icon-32.png?v=4", type: "image/png", sizes: "32x32" },
      { url: "/icon-256.png?v=4", type: "image/png", sizes: "256x256" },
    ],
    apple: "/icon-256.png?v=4",
  },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="id" className={`${displayFont.variable} ${bodyFont.variable} ${monoFont.variable}`}>
      <body>
        {children}
        <JobActivityCenter />
      </body>
    </html>
  );
}
