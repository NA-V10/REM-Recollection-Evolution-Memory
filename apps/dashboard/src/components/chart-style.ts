/** Shared Recharts styling, so every chart has the same axes and tooltip. */
export const AXIS = {
  stroke: "var(--color-line)",
  tick: { fill: "var(--color-muted)", fontSize: 12 },
  tickLine: false,
} as const;

export const TOOLTIP = {
  contentStyle: {
    background: "var(--color-raised)",
    border: "1px solid var(--color-line)",
    borderRadius: 6,
    fontSize: 12,
  },
  labelStyle: { color: "var(--color-muted)" },
  itemStyle: { color: "var(--color-ink)" },
  cursor: { stroke: "var(--color-muted)", strokeWidth: 1, fill: "var(--color-raised)" },
} as const;
