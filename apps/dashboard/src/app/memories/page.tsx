"use client";

import { AlertTriangle, Lock } from "lucide-react";
import { useDeferredValue, useState } from "react";

import { MemorySheet } from "@/components/memory-sheet";
import { usePager } from "@/components/pager";
import { PageHeader } from "@/components/page-header";
import { Empty, Loaded } from "@/components/states";
import { KindBadge, StateBadge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/form";
import { useApi } from "@/lib/api";
import { dateTime } from "@/lib/format";
import type { Memory, Page } from "@/lib/types";

const TYPES = [
  { value: "", label: "All types" },
  { value: "episodic", label: "Episodic" },
  { value: "semantic", label: "Semantic" },
  { value: "procedural", label: "Procedural" },
];
const STATES = [
  { value: "", label: "Active" },
  { value: "provisional", label: "Provisional" },
  { value: "developing", label: "Developing" },
  { value: "stable", label: "Stable" },
  { value: "archived", label: "Archived" },
];
const CONFIDENCE = ["0", "0.5", "0.7", "0.8", "0.9"].map((v) => ({
  value: v,
  label: v === "0" ? "Any confidence" : `Confidence ≥ ${v}`,
}));

export default function MemoriesPage() {
  const [filters, setFilters] = useState({ q: "", memory_type: "", state: "", min_confidence: "0" });
  const [selected, setSelected] = useState<string | null>(null);
  const pager = usePager();
  const q = useDeferredValue(filters.q);
  const memories = useApi<Page<Memory>>("/memories", { ...filters, q, limit: 50, cursor: pager.cursor });

  function change(name: keyof typeof filters, value: string) {
    setFilters({ ...filters, [name]: value });
    pager.reset();
  }

  return (
    <>
      <PageHeader title="Memories">
        <Input
          type="search"
          placeholder="Search content"
          aria-label="Search content"
          className="w-56"
          value={filters.q}
          onChange={(e) => change("q", e.target.value)}
        />
        <Select aria-label="Type" options={TYPES} value={filters.memory_type} onChange={(e) => change("memory_type", e.target.value)} />
        <Select aria-label="State" options={STATES} value={filters.state} onChange={(e) => change("state", e.target.value)} />
        <Select
          aria-label="Confidence"
          options={CONFIDENCE}
          value={filters.min_confidence}
          onChange={(e) => change("min_confidence", e.target.value)}
        />
      </PageHeader>
      <Card>
        <Loaded
          result={memories}
          isEmpty={(page) => page.items.length === 0}
          empty={<Empty title="No memories match">Change the filters, or record some experiences.</Empty>}
        >
          {(page) => (
            <>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[760px] text-left">
                  <thead className="text-xs text-muted">
                    <tr className="border-b border-line">
                      <th className="pb-2 font-normal">Memory</th>
                      <th className="pb-2 font-normal">Type</th>
                      <th className="pb-2 font-normal">State</th>
                      <th className="pb-2 pr-4 text-right font-normal">Confidence</th>
                      <th className="pb-2 font-normal">Updated</th>
                    </tr>
                  </thead>
                  <tbody>
                    {page.items.map((m) => (
                      <tr key={m.id} className="border-b border-line last:border-0 hover:bg-raised">
                        <td className="max-w-lg py-2 pr-4">
                          <button
                            type="button"
                            className="flex w-full items-center gap-1.5 text-left"
                            onClick={() => setSelected(m.id)}
                          >
                            {m.protected && <Lock aria-label="Protected" className="size-3.5 shrink-0" />}
                            {m.conflicted && (
                              <AlertTriangle aria-label="Conflicting evidence" className="size-3.5 shrink-0 text-warning" />
                            )}
                            <span className="truncate">{m.content}</span>
                          </button>
                        </td>
                        <td className="pr-4">
                          <KindBadge kind={m.memory_type} />
                        </td>
                        <td className="pr-4">
                          <StateBadge state={m.state} />
                        </td>
                        <td className="pr-4 text-right tabular-nums">{m.confidence.toFixed(2)}</td>
                        <td className="whitespace-nowrap text-muted">{dateTime(m.updated_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {pager.controls(page.next_cursor)}
            </>
          )}
        </Loaded>
      </Card>
      <MemorySheet memoryId={selected} onSelect={setSelected} />
    </>
  );
}
