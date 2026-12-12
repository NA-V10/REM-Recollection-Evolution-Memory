"use client";

import { Ban } from "lucide-react";
import { useState } from "react";

import { useAgent } from "@/components/agent-provider";
import { ChangeList } from "@/components/change-list";
import { MemorySheet } from "@/components/memory-sheet";
import { PageHeader } from "@/components/page-header";
import { usePager } from "@/components/pager";
import { SleepButton } from "@/components/sleep-button";
import { StageTimeline } from "@/components/stage-timeline";
import { Empty, Failure, Loaded } from "@/components/states";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { send, useApi } from "@/lib/api";
import { cn, count, dateTime, duration, words } from "@/lib/format";
import type { Cycle, CycleDetail, Page } from "@/lib/types";

const isActive = (c?: Cycle) => c?.status === "pending" || c?.status === "running";

export default function SleepPage() {
  const pager = usePager();
  const [chosen, setChosen] = useState<string | null>(null);
  const cycles = useApi<Page<Cycle>>(
    "/sleep",
    { limit: 20, cursor: pager.cursor },
    { refreshInterval: (page) => (page?.items.some(isActive) ? 1_000 : 5_000) },
  );
  const items = cycles.data?.items ?? [];
  const id = items.some((c) => c.id === chosen) ? chosen : (items[0]?.id ?? null);
  return (
    <>
      <PageHeader title="Sleep">
        <SleepButton
          onChange={(cycle) => {
            pager.reset();
            setChosen(cycle.id);
            cycles.mutate();
          }}
        />
      </PageHeader>
      <Loaded
        result={cycles}
        isEmpty={(page) => page.items.length === 0}
        empty={
          <Card>
            <Empty title="This agent has not slept yet">Start a cycle, or wait for a configured trigger.</Empty>
          </Card>
        }
      >
        {(page) => (
          <div className="grid items-start gap-4 lg:grid-cols-[280px_1fr]">
            <Card title="Cycles">
              <ul className="space-y-1">
                {page.items.map((c) => (
                  <li key={c.id}>
                    <button
                      type="button"
                      aria-current={c.id === id}
                      onClick={() => setChosen(c.id)}
                      className={cn("w-full rounded-md p-2 text-left hover:bg-raised", c.id === id && "bg-raised")}
                    >
                      <span className="flex items-center justify-between gap-2">
                        <StatusBadge status={c.status} />
                        <span className="text-xs text-muted">{words(c.trigger)}</span>
                      </span>
                      <span className="mt-1 block text-xs text-muted">{dateTime(c.requested_at)}</span>
                    </button>
                  </li>
                ))}
              </ul>
              {pager.controls(page.next_cursor)}
            </Card>
            {id && <CyclePanel key={id} id={id} onChange={() => cycles.mutate()} />}
          </div>
        )}
      </Loaded>
    </>
  );
}

function CyclePanel({ id, onChange }: { id: string; onChange: () => void }) {
  const { agent } = useAgent();
  const [memory, setMemory] = useState<string | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const detail = useApi<CycleDetail>(
    `/sleep/${id}`,
    {},
    { refreshInterval: (c) => (c === undefined || isActive(c) ? 1_000 : 0), keepPreviousData: false },
  );

  async function cancel() {
    setError(null);
    try {
      await send("POST", `/sleep/${id}/cancel`, {}, agent);
      await detail.mutate();
      onChange();
    } catch (cause) {
      setError(cause as Error);
    }
  }

  return (
    <Loaded result={detail}>
      {(c) => (
        <div className="min-w-0 space-y-4">
          <Card
            title={c.status === "running" ? `Running: ${c.current_stage ?? "starting"}` : words(c.status)}
            description={`Attempt ${c.attempt}, ${words(c.trigger).toLowerCase()} trigger, cycle ${c.id}`}
            action={
              isActive(c) && (
                <Button size="small" onClick={cancel} disabled={c.cancel_requested}>
                  <Ban /> {c.cancel_requested ? "Cancelling" : "Cancel"}
                </Button>
              )
            }
          >
            {error && <Failure error={error} />}
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {[
                ["Duration", c.metrics.duration_ms === undefined ? "–" : duration(c.metrics.duration_ms)],
                ["Experiences", count(c.metrics.experiences ?? 0)],
                ["Created", count(c.metrics.created ?? 0)],
                ["Updated", count(c.metrics.updated ?? 0)],
                ["Archived", count(c.metrics.archived ?? 0)],
                ["Links", count(c.metrics.linked ?? 0)],
                ["LLM tokens", count(c.metrics.llm_tokens ?? 0)],
                ["Need approval", count(c.metrics.proposed ?? 0)],
              ].map(([label, value]) => (
                <div key={label}>
                  <dt className="text-xs text-muted">{label}</dt>
                  <dd className="text-lg font-semibold">{value}</dd>
                </div>
              ))}
            </dl>
          </Card>
          {c.errors.length > 0 && (
            <Card title="Errors">
              <ul className="space-y-1">
                {c.errors.map((e, i) => (
                  <li key={i}>
                    Attempt {e.attempt}: {e.error} <span className="text-muted">({e.retrying ? "retried" : "gave up"})</span>
                  </li>
                ))}
              </ul>
            </Card>
          )}
          <Card title="Execution timeline" description="Time spent in each stage">
            {c.stages.length ? <StageTimeline stages={c.stages} /> : <Empty title="No stage has started" />}
          </Card>
          {c.report && c.report.warnings.length + c.report.rejected.length > 0 && (
            <Card title="Warnings and rejected changes">
              <ul className="list-disc space-y-1 pl-4">
                {[...c.report.warnings, ...c.report.rejected].map((text, i) => (
                  <li key={i} className="break-words">
                    {text}
                  </li>
                ))}
              </ul>
            </Card>
          )}
          {c.status === "completed" && (
            <Card title="Memory changes">
              {c.changes.length ? (
                <ChangeList changes={c.changes} onSelect={setMemory} />
              ) : (
                <Empty title="No memory was created, changed or archived" />
              )}
            </Card>
          )}
          <MemorySheet memoryId={memory} onSelect={setMemory} />
        </div>
      )}
    </Loaded>
  );
}
