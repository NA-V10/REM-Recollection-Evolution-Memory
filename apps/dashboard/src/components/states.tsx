"use client";

import { AlertTriangle, Inbox } from "lucide-react";

import { ApiError } from "@/lib/api";

import { useAgent } from "./agent-provider";
import { Button } from "./ui/button";

export function Loading({ rows = 4 }: { rows?: number }) {
  return (
    <div role="status" aria-label="Loading" className="space-y-2">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="h-9 animate-pulse rounded-md bg-raised" />
      ))}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-1 py-10 text-center">
      <Inbox className="size-6 text-muted" />
      <p className="font-medium">{title}</p>
      {children && <div className="max-w-md text-sm text-muted">{children}</div>}
    </div>
  );
}

export function Failure({ error, retry }: { error: Error; retry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-2 rounded-md border border-critical p-3 text-sm">
      <AlertTriangle className="size-4 text-critical" />
      <span>{error.message}</span>
      {error instanceof ApiError && error.requestId && (
        <span className="font-mono text-xs text-muted">request {error.requestId}</span>
      )}
      {retry && (
        <Button size="small" onClick={retry}>
          Try again
        </Button>
      )}
    </div>
  );
}

interface Result<T> {
  data?: T;
  error?: Error;
  mutate: () => unknown;
}

/** Shows the loading, error and empty states of a request, and its children once there is data. */
export function Loaded<T>({
  result,
  empty,
  isEmpty,
  children,
}: {
  result: Result<T>;
  empty?: React.ReactNode;
  isEmpty?: (data: T) => boolean;
  children: (data: T) => React.ReactNode;
}) {
  const { agent, agents, error: agentsError, isLoading } = useAgent();
  const { data, error, mutate } = result;
  if (agentsError) return <Failure error={agentsError} />;
  if (!agent && !isLoading && agents.length === 0) {
    return <Empty title="No agents yet">Send an experience through the SDK or API to create one.</Empty>;
  }
  if (error && !data) return <Failure error={error} retry={() => mutate()} />;
  if (data === undefined) return <Loading />;
  return (
    <>
      {error && <Failure error={error} retry={() => mutate()} />}
      {isEmpty?.(data) ? empty : children(data)}
    </>
  );
}
