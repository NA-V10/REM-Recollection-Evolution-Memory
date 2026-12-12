import { dateTime, words } from "@/lib/format";
import type { Version } from "@/lib/types";

import { Badge, StateBadge } from "./ui/badge";

/** Memory changes as a list. Selecting one opens its memory. */
export function ChangeList({ changes, onSelect }: { changes: Version[]; onSelect?: (memoryId: string) => void }) {
  return (
    <ol className="divide-y divide-line">
      {changes.map((v) => (
        <li key={`${v.memory_id}-${v.version}`}>
          <button
            type="button"
            disabled={!onSelect}
            onClick={() => onSelect?.(v.memory_id)}
            className="w-full rounded px-1 py-2.5 text-left enabled:hover:bg-raised"
          >
            <span className="flex flex-wrap items-center gap-2 text-xs text-muted">
              <Badge>{words(v.change_type)}</Badge>
              <StateBadge state={v.state} />
              <time dateTime={v.created_at}>{dateTime(v.created_at)}</time>
              <span>
                v{v.version}, confidence {v.confidence.toFixed(2)}
              </span>
            </span>
            <span className="mt-1 block break-words">{v.content}</span>
            <span className="mt-0.5 block text-xs text-muted">{v.reason}</span>
          </button>
        </li>
      ))}
    </ol>
  );
}
