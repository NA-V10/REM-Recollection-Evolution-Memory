"use client";

import useSWR, { type SWRConfiguration } from "swr";

import { useAgent } from "@/components/agent-provider";

type Query = Record<string, string | number | boolean | string[] | null | undefined>;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly requestId?: string,
  ) {
    super(message);
  }
}

export function buildUrl(path: string, query: Query = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    for (const item of Array.isArray(value) ? value : [value]) params.append(key, String(item));
  }
  const text = params.toString();
  return `/api/rem${path}${text ? `${path.includes("?") ? "&" : "?"}${text}` : ""}`;
}

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (response.ok) return response.status === 204 ? (undefined as T) : response.json();
  const body = await response.json().catch(() => null);
  const problems: { field: string; problem: string }[] = body?.error?.details?.problems ?? [];
  const detail = problems.map((p) => `${p.field}: ${p.problem}`).join("; ");
  throw new ApiError(
    [body?.error?.message ?? `HTTP ${response.status}`, detail].filter(Boolean).join(". "),
    response.status,
    body?.error?.request_id,
  );
}

/** Reads from the API for the selected agent. Pass `null` as path to wait. */
export function useApi<T>(path: string | null, query: Query = {}, options?: SWRConfiguration<T, ApiError>) {
  const { agent } = useAgent();
  const url = path && agent ? buildUrl(path, { agent_id: agent, ...query }) : null;
  return useSWR<T, ApiError>(url, request, { keepPreviousData: true, ...options });
}

/** Reads something that belongs to the tenant rather than to one agent. */
export function useTenantApi<T>(path: string | null, options?: SWRConfiguration<T, ApiError>) {
  return useSWR<T, ApiError>(path && buildUrl(path), request, options);
}

export function send<T>(method: "POST" | "PATCH", path: string, body: unknown, agent?: string | null) {
  return request<T>(buildUrl(path, { agent_id: agent }), { method, body: JSON.stringify(body ?? {}) });
}
