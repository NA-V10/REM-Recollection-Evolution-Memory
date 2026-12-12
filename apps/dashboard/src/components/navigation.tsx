"use client";

import {
  Brain,
  FlaskConical,
  History,
  LayoutDashboard,
  Moon,
  Settings,
  ShieldCheck,
  Waypoints,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { cn } from "@/lib/format";

import { useAgent } from "./agent-provider";
import { Select } from "./ui/form";

const PAGES = [
  ["/", "Overview", LayoutDashboard],
  ["/memories", "Memories", Brain],
  ["/sleep", "Sleep", Moon],
  ["/graph", "Graph", Waypoints],
  ["/timeline", "Timeline", History],
  ["/approvals", "Approvals", ShieldCheck],
  ["/evaluation", "Evaluation", FlaskConical],
  ["/settings", "Configuration", Settings],
] as const;

export function Navigation() {
  const path = usePathname();
  const { agent, agents, select } = useAgent();
  return (
    <aside className="flex shrink-0 flex-col gap-4 border-b border-line p-3 md:sticky md:top-0 md:h-dvh md:w-52 md:border-r md:border-b-0">
      <p className="px-2 text-lg font-semibold tracking-wide">REM</p>
      <label className="flex flex-col gap-1 px-2 text-xs text-muted">
        Agent
        <Select
          className="w-full"
          value={agent ?? ""}
          disabled={agents.length === 0}
          onChange={(e) => select(e.target.value)}
          options={
            agents.length
              ? agents.map((a) => ({ value: a.agent_id, label: a.name }))
              : [{ value: "", label: "No agents" }]
          }
        />
      </label>
      <nav className="flex gap-0.5 overflow-x-auto md:flex-col">
        {PAGES.map(([href, label, Icon]) => {
          const active = href === "/" ? path === "/" : path.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex items-center gap-2 rounded-md px-2 py-1.5 text-sm whitespace-nowrap text-muted hover:text-ink",
                active && "bg-raised text-ink",
              )}
            >
              <Icon className="size-4" />
              {label}
            </Link>
          );
        })}
      </nav>
    </aside>
  );
}
