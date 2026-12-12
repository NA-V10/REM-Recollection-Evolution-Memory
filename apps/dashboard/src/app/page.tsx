"use client";

import Link from "next/link";
import { useState } from "react";

import { ChangeList } from "@/components/change-list";
import { GrowthChart } from "@/components/growth-chart";
import { MemorySheet } from "@/components/memory-sheet";
import { PageHeader } from "@/components/page-header";
import { SleepButton } from "@/components/sleep-button";
import { Empty, Loaded } from "@/components/states";
import { Card } from "@/components/ui/card";
import { useApi } from "@/lib/api";
import { count, words } from "@/lib/format";
import type { MemoryState, Overview } from "@/lib/types";

function Tile({ label, value, note, href }: { label: string; value: number; note?: string; href?: string }) {
  const body = (
    <>
      <p className="text-xs text-muted">{label}</p>
      <p className="mt-1 text-2xl font-semibold">{count(value)}</p>
      <p className="mt-0.5 min-h-4 text-xs text-muted">{note}</p>
    </>
  );
  const style = "block rounded-lg border border-line bg-surface p-3";
  return href ? (
    <Link href={href} className={`${style} hover:bg-raised`}>
      {body}
    </Link>
  ) : (
    <div className={style}>{body}</div>
  );
}

const STATES: MemoryState[] = ["provisional", "developing", "stable", "archived"];

export default function OverviewPage() {
  const overview = useApi<Overview>("/overview", {}, { refreshInterval: 5_000 });
  const [selected, setSelected] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="Overview">
        <SleepButton onChange={() => overview.mutate()} />
      </PageHeader>
      <Loaded result={overview}>
        {(o) => (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
              <Tile label="Experiences" value={o.experiences} note={`${count(o.pending_experiences)} awaiting sleep`} />
              <Tile label="Active memories" value={o.active_memories} href="/memories" />
              <Tile
                label="Consolidated knowledge"
                value={o.consolidated_memories}
                note={`${count(o.conflicted_memories)} with open conflicts`}
              />
              <Tile label="Archived" value={o.archived_memories} note="Can be restored" />
              <Tile
                label="Active sleep cycles"
                value={o.active_cycles}
                note={o.pending_proposals ? `${count(o.pending_proposals)} awaiting approval` : undefined}
                href="/sleep"
              />
            </div>
            <div className="grid gap-4 lg:grid-cols-3">
              <Card title="Memory growth" description="Memories created to date, by type" className="lg:col-span-2">
                {o.growth.length ? <GrowthChart data={o.growth} /> : <Empty title="No memories yet" />}
              </Card>
              <Card title="Maturity" description="Memories in each state">
                <table className="w-full">
                  <tbody>
                    {STATES.map((s) => (
                      <tr key={s} className="border-b border-line last:border-0">
                        <td className="py-2">{words(s)}</td>
                        <td className="py-2 text-right tabular-nums">{count(o.by_state[s])}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Card>
            </div>
            <Card title="Recent learning" description="Latest changes made during sleep">
              {o.recent.length ? (
                <ChangeList changes={o.recent} onSelect={setSelected} />
              ) : (
                <Empty title="Nothing learned yet">Start a sleep cycle to consolidate experiences.</Empty>
              )}
            </Card>
          </div>
        )}
      </Loaded>
      <MemorySheet memoryId={selected} onSelect={setSelected} />
    </>
  );
}
