import { Archive, Ban, CheckCircle2, CircleDashed, CircleDot, Clock, Loader2, XCircle } from "lucide-react";

import { cn, KIND_COLOR, words } from "@/lib/format";
import type { GraphNode, MemoryState, Status } from "@/lib/types";

export function Badge({ className, ...props }: React.ComponentProps<"span">) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded border border-line px-1.5 py-0.5 text-xs whitespace-nowrap text-ink [&_svg]:size-3",
        className,
      )}
      {...props}
    />
  );
}

export function KindBadge({ kind }: { kind: GraphNode["kind"] }) {
  return (
    <Badge>
      <span className="size-2 rounded-full" style={{ background: KIND_COLOR[kind] }} />
      {words(kind)}
    </Badge>
  );
}

const STATES = { provisional: CircleDashed, developing: CircleDot, stable: CheckCircle2, archived: Archive };

export function StateBadge({ state }: { state: MemoryState }) {
  const Icon = STATES[state];
  return (
    <Badge className={cn(state === "archived" && "text-muted")}>
      <Icon />
      {words(state)}
    </Badge>
  );
}

const STATUSES = {
  pending: [Clock, "text-muted"],
  running: [Loader2, "text-accent animate-spin"],
  completed: [CheckCircle2, "text-good"],
  failed: [XCircle, "text-critical"],
  cancelled: [Ban, "text-muted"],
} as const;

export function StatusBadge({ status }: { status: Status }) {
  const [Icon, color] = STATUSES[status];
  return (
    <Badge>
      <Icon className={color} />
      {words(status)}
    </Badge>
  );
}
