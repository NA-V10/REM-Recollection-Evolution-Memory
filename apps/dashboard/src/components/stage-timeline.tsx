import { duration, words } from "@/lib/format";
import type { Stage } from "@/lib/types";

import { StatusBadge } from "./ui/badge";

/** A short, readable version of the numbers a stage reported. */
function facts(stage: Stage) {
  if (stage.error) return stage.error;
  return Object.entries(stage.metrics)
    .filter(([, v]) => (Array.isArray(v) ? v.length > 0 : Boolean(v)))
    .map(([k, v]) => `${words(k).toLowerCase()}: ${Array.isArray(v) ? v.join(", ") : String(v)}`)
    .join(" · ");
}

/** Stages as a waterfall. Bars start where the earlier stages of the same attempt ended. */
export function StageTimeline({ stages }: { stages: Stage[] }) {
  const attempts = [...new Set(stages.map((s) => s.attempt))];
  return attempts.map((attempt) => {
    const rows = stages.filter((s) => s.attempt === attempt);
    const sum = (list: Stage[]) => list.reduce((total, s) => total + (s.duration_ms ?? 0), 0);
    const total = Math.max(1, sum(rows));
    return (
      <div key={attempt} className="mb-4 last:mb-0">
        {attempts.length > 1 && <p className="mb-1 text-xs text-muted">Attempt {attempt}</p>}
        <table className="w-full table-fixed">
          <colgroup>
            <col className="w-36" />
            <col />
            <col className="w-20" />
          </colgroup>
          <thead className="sr-only">
            <tr>
              <th>Stage</th>
              <th>Timeline</th>
              <th>Duration</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((s, i) => (
              <tr key={s.stage} className="border-b border-line align-top last:border-0">
                <th scope="row" className="py-2 text-left font-normal">
                  {words(s.stage)}
                  {s.status !== "completed" && (
                    <span className="mt-1 block">
                      <StatusBadge status={s.status} />
                    </span>
                  )}
                </th>
                <td className="py-2">
                  <div className="relative h-4" title={`${words(s.stage)}: ${duration(s.duration_ms ?? 0)}`}>
                    <div
                      className="absolute h-3 min-w-0.5 rounded-sm bg-accent"
                      style={{
                        left: `${(sum(rows.slice(0, i)) / total) * 100}%`,
                        width: `${((s.duration_ms ?? 0) / total) * 100}%`,
                      }}
                    />
                  </div>
                  <p className="text-xs break-words text-muted">{facts(s)}</p>
                </td>
                <td className="py-2 text-right tabular-nums">
                  {s.duration_ms === null ? "–" : duration(s.duration_ms)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  });
}
