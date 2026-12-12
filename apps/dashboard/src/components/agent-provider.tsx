"use client";

import { createContext, useCallback, useContext, useMemo, useSyncExternalStore } from "react";

import { useTenantApi } from "@/lib/api";
import type { Agent, Page } from "@/lib/types";

const KEY = "rem.agent";
const CHANGED = "rem.agent-changed";

interface Value {
  agent: string | null;
  agents: Agent[];
  error?: Error;
  isLoading: boolean;
  select: (agent: string) => void;
}

const Context = createContext<Value>({ agent: null, agents: [], isLoading: true, select: () => {} });
export const useAgent = () => useContext(Context);

function subscribe(notify: () => void) {
  window.addEventListener(CHANGED, notify);
  window.addEventListener("storage", notify);
  return () => {
    window.removeEventListener(CHANGED, notify);
    window.removeEventListener("storage", notify);
  };
}

export function AgentProvider({ children }: { children: React.ReactNode }) {
  const { data, error, isLoading } = useTenantApi<Page<Agent>>("/agents?limit=200", { refreshInterval: 15_000 });
  const stored = useSyncExternalStore(
    subscribe,
    () => localStorage.getItem(KEY),
    () => null,
  );
  const select = useCallback((agent: string) => {
    localStorage.setItem(KEY, agent);
    window.dispatchEvent(new Event(CHANGED));
  }, []);
  const value = useMemo(() => {
    const agents = data?.items ?? [];
    const known = agents.some((a) => a.agent_id === stored);
    return { agent: known ? stored : (agents[0]?.agent_id ?? null), agents, error, isLoading, select };
  }, [data, error, isLoading, stored, select]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}
