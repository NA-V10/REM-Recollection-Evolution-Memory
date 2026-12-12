import type { Metadata } from "next";

import { AgentProvider } from "@/components/agent-provider";
import { Navigation } from "@/components/navigation";

import "./globals.css";

export const metadata: Metadata = { title: "REM", description: "The sleep engine for AI agents" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" data-theme="dark">
      <body className="font-sans antialiased">
        <AgentProvider>
          <div className="flex min-h-dvh flex-col md:flex-row">
            <Navigation />
            <main className="min-w-0 flex-1 p-4 md:p-6">{children}</main>
          </div>
        </AgentProvider>
      </body>
    </html>
  );
}
