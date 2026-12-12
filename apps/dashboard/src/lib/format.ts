import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

import type { GraphNode } from "./types";

export const cn = (...values: ClassValue[]) => twMerge(clsx(values));

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const full = new Intl.NumberFormat("en");
export const count = (value: number) => (value < 10_000 ? full : compact).format(value);
export const percent = (value: number) => `${(value * 100).toFixed(1)}%`;

export function duration(ms: number) {
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${(ms / 60_000).toFixed(1)} min`;
}

export const dateTime = (iso: string) =>
  new Date(iso).toLocaleString("en", { dateStyle: "medium", timeStyle: "short" });

export const words = (value: string) => {
  const text = value.replaceAll("_", " ").replace(/\b(bm25|mmr|llm|rem)\b/g, (acronym) => acronym.toUpperCase());
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export const KIND_COLOR: Record<GraphNode["kind"], string> = {
  episodic: "var(--color-episodic)",
  semantic: "var(--color-semantic)",
  procedural: "var(--color-procedural)",
  entity: "var(--color-entity)",
};
