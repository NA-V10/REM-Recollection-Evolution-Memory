"use client";

import { AlertTriangle, Archive, HelpCircle, Lock, RotateCcw } from "lucide-react";
import { useState } from "react";
import { useSWRConfig } from "swr";

import { send, useApi } from "@/lib/api";
import { dateTime, words } from "@/lib/format";
import type { MemoryDetail, Version } from "@/lib/types";

import { useAgent } from "./agent-provider";
import { ChangeList } from "./change-list";
import { Failure, Loaded } from "./states";
import { Badge, KindBadge, StateBadge } from "./ui/badge";
import { Button } from "./ui/button";
import { Sheet } from "./ui/sheet";

const STANCE = { supports: "Supports", contradicts: "Contradicts", historical: "Supported an earlier version" };

/** Everything known about one memory. Open while `memoryId` is set. */
export function MemorySheet({
  memoryId,
  onSelect,
}: {
  memoryId: string | null;
  onSelect: (id: string | null) => void;
}) {
  return (
    <Sheet open={memoryId !== null} onClose={() => onSelect(null)} title="Memory">
      {memoryId && <Detail key={memoryId} id={memoryId} onSelect={onSelect} />}
    </Sheet>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="mb-1.5 text-xs font-medium text-muted">{title}</h3>
      {children}
    </section>
  );
}

function Detail({ id, onSelect }: { id: string; onSelect: (id: string) => void }) {
  const { agent } = useAgent();
  const { mutate } = useSWRConfig();
  const memory = useApi<MemoryDetail>(`/memories/${id}`, {}, { keepPreviousData: false });
  const history = useApi<Version[]>(`/memories/${id}/history`, {}, { keepPreviousData: false });
  const [error, setError] = useState<Error | null>(null);

  async function act(action: "archive" | "restore") {
    setError(null);
    try {
      await send("POST", `/memories/${id}/${action}`, { reason: "Changed in the dashboard" }, agent);
      await mutate(() => true); // every list may show this memory
    } catch (cause) {
      setError(cause as Error);
    }
  }

  return (
    <Loaded result={memory}>
      {(m) => (
        <div className="space-y-5">
          <div className="flex flex-wrap gap-1.5">
            <KindBadge kind={m.memory_type} />
            <StateBadge state={m.state} />
            {m.protected && (
              <Badge>
                <Lock /> Protected
              </Badge>
            )}
            {m.conflicted && (
              <Badge>
                <AlertTriangle className="text-warning" /> Conflicting evidence
              </Badge>
            )}
            {m.is_hypothesis && (
              <Badge>
                <HelpCircle /> Hypothesis
              </Badge>
            )}
          </div>
          <p className="text-base leading-relaxed break-words whitespace-pre-wrap">{m.content}</p>
          <dl className="grid grid-cols-3 gap-3 text-sm">
            {[
              ["Confidence", m.confidence.toFixed(2)],
              ["Importance", m.importance.toFixed(2)],
              ["Recalled", `${m.access_count}×`],
              ["Version", m.version],
              ["Last observed", dateTime(m.observed_at)],
              ["Updated", dateTime(m.updated_at)],
            ].map(([label, value]) => (
              <div key={label}>
                <dt className="text-xs text-muted">{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          {error && <Failure error={error} />}
          {m.state === "archived" ? (
            <Button onClick={() => act("restore")}>
              <RotateCcw /> Restore
            </Button>
          ) : (
            <Button onClick={() => act("archive")}>
              <Archive /> Archive
            </Button>
          )}
          <Section title={`Evidence (${m.evidence.length})`}>
            {m.evidence.length === 0 && <p className="text-muted">Written directly, without an experience.</p>}
            <ul className="space-y-2">
              {m.evidence.map(({ experience: x, stance }) => (
                <li key={x.id} className="rounded-md border border-line p-2">
                  <p className="text-xs text-muted">
                    {STANCE[stance]}, {words(x.event_type).toLowerCase()} in {x.session_id},{" "}
                    {dateTime(x.occurred_at)}
                  </p>
                  <p className="mt-1 break-words">{x.content}</p>
                </li>
              ))}
            </ul>
          </Section>
          <Section title={`Associated memories (${m.related.length})`}>
            {m.related.length === 0 && <p className="text-muted">No links yet.</p>}
            <ul className="space-y-1">
              {m.related.map((r) => (
                <li key={`${r.memory_id}-${r.type}-${r.direction}`}>
                  <button
                    type="button"
                    className="w-full rounded p-1 text-left hover:bg-raised"
                    onClick={() => onSelect(r.memory_id)}
                  >
                    <span className="text-xs text-muted">
                      {r.direction === "in" ? "← " : "→ "}
                      {words(r.type)}
                      {r.is_hypothesis && " (hypothesis)"}
                      {r.basis && `, ${r.basis}`}
                    </span>
                    <span className="block break-words">{r.content}</span>
                  </button>
                </li>
              ))}
            </ul>
          </Section>
          {m.entities.length > 0 && (
            <Section title="Entities">
              <div className="flex flex-wrap gap-1">
                {m.entities.map((e) => (
                  <Badge key={e}>{e}</Badge>
                ))}
              </div>
            </Section>
          )}
          <Section title="History">
            <Loaded result={history}>{(versions) => <ChangeList changes={versions.toReversed()} />}</Loaded>
          </Section>
        </div>
      )}
    </Loaded>
  );
}
