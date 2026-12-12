"use client";

import { Area, AreaChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { count, KIND_COLOR, words } from "@/lib/format";
import type { MemoryType, Overview } from "@/lib/types";

import { AXIS, TOOLTIP } from "./chart-style";

const TYPES: MemoryType[] = ["episodic", "semantic", "procedural"];

/** Memories ever created, by type. */
export function GrowthChart({ data }: { data: Overview["growth"] }) {
  return (
    <ResponsiveContainer width="100%" height={240}>
      <AreaChart data={data} margin={{ top: 4, right: 12, left: -12, bottom: 0 }}>
        <CartesianGrid vertical={false} stroke="var(--color-line)" />
        <XAxis dataKey="date" {...AXIS} minTickGap={40} />
        <YAxis {...AXIS} allowDecimals={false} tickFormatter={count} />
        <Tooltip {...TOOLTIP} />
        <Legend iconType="circle" iconSize={8} formatter={(v) => <span className="text-muted">{v}</span>} />
        {TYPES.map((type) => (
          <Area
            key={type}
            type="linear"
            dataKey={type}
            name={words(type)}
            stackId="all"
            stroke={KIND_COLOR[type]}
            strokeWidth={2}
            fill={KIND_COLOR[type]}
            fillOpacity={0.12}
            dot={data.length < 2 ? { r: 4 } : false}
            isAnimationActive={false}
          />
        ))}
      </AreaChart>
    </ResponsiveContainer>
  );
}
