"use client";

import { Download, FlaskConical } from "lucide-react";
import { useState } from "react";

import { IntervalPlot } from "@/components/interval-plot";
import { PageHeader } from "@/components/page-header";
import { Empty, Failure, Loading } from "@/components/states";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/form";
import { buildUrl, send, useTenantApi } from "@/lib/api";
import { count, dateTime, duration, percent, words } from "@/lib/format";
import type { Evaluation, Page } from "@/lib/types";

const isActive = (e: Evaluation) => e.status === "pending" || e.status === "running";
const points = (v: number) => (v * 100).toFixed(1);
const whole = (v: number) => count(Math.round(v));

const PLOTS: { metric: string; title: string; hint: string; format: (v: number) => string; max?: number }[] = [
  { metric: "task_success", title: "Task success", hint: "Higher is better", format: percent, max: 1 },
  { metric: "repeated_mistake_rate", title: "Repeated mistakes", hint: "Lower is better", format: percent, max: 1 },
  { metric: "retrieval_recall", title: "Retrieval recall", hint: "Higher is better", format: percent, max: 1 },
  { metric: "retrieval_precision", title: "Retrieval precision", hint: "Falls when duplicates are merged", format: percent, max: 1 },
  { metric: "contradiction_rate", title: "Outdated answers", hint: "Lower is better", format: percent, max: 1 },
  { metric: "context_tokens", title: "Context tokens per task", hint: "Lower is better", format: whole },
  { metric: "active_memories", title: "Active memories at the end", hint: "Lower is better", format: whole },
  { metric: "learning_gain", title: "Learning gain", hint: "Success after sleep minus success before it", format: percent },
  { metric: "sleep_latency_ms", title: "Sleep latency", hint: "Mean per cycle", format: duration },
  { metric: "sleep_cost_usd", title: "Sleep cost", hint: "Zero with the rule-based reflector", format: (v) => `$${v.toFixed(4)}` },
];

export default function EvaluationPage() {
  const list = useTenantApi<Page<Evaluation>>("/evaluations", {
    refreshInterval: (page) => (page?.items.some(isActive) ? 3_000 : 0),
  });
  const options = useTenantApi<Record<string, string>>("/evaluations/configurations");
  const [chosen, setChosen] = useState<string | null>(null);
  const [compared, setCompared] = useState("");
  const [seeds, setSeeds] = useState(3);
  const [ablations, setAblations] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  async function run() {
    setError(null);
    try {
      const body = {
        name: ablations ? "Ablation study" : "Main comparison",
        seeds: Array.from({ length: seeds }, (_, i) => i),
        ...(ablations && options.data ? { configurations: Object.keys(options.data) } : {}),
      };
      const created = await send<Evaluation>("POST", "/evaluations/run", body);
      setChosen(created.id);
      await list.mutate();
    } catch (cause) {
      setError(cause as Error);
    }
  }

  const items = list.data?.items ?? [];
  const current = items.find((e) => e.id === chosen) ?? items[0];
  const other = items.find((e) => e.id === compared && e.id !== current?.id);
  const label = (e: Evaluation) => `${e.name}, ${dateTime(e.created_at)}`;
  const problem = error ?? list.error;

  return (
    <>
      <PageHeader title="Evaluation">
        <label className="flex items-center gap-1.5 text-sm">
          Seeds
          <Input
            type="number"
            min={1}
            max={50}
            className="w-16"
            value={seeds}
            onChange={(e) => setSeeds(Math.min(50, Math.max(1, e.target.valueAsNumber || 1)))}
          />
        </label>
        <label className="flex items-center gap-1.5 text-sm">
          <input
            type="checkbox"
            checked={ablations}
            disabled={!options.data}
            onChange={(e) => setAblations(e.target.checked)}
          />
          Ablations
        </label>
        <Button variant="primary" onClick={run}>
          <FlaskConical /> Run REM Bench
        </Button>
      </PageHeader>
      <div className="space-y-4">
        {problem && <Failure error={problem} />}
        {!list.data && !list.error && <Loading />}
        {list.data && !current && (
          <Card>
            <Empty title="No benchmark runs yet">
              A run compares no memory, raw memory and REM on the same synthetic scenarios. It uses temporary agents
              and does not touch yours.
            </Empty>
          </Card>
        )}
        {current && (
          <div className="flex flex-wrap items-center gap-2">
            <Select
              aria-label="Run"
              value={current.id}
              onChange={(e) => setChosen(e.target.value)}
              options={items.map((e) => ({ value: e.id, label: label(e) }))}
            />
            <Select
              aria-label="Compare with"
              value={other?.id ?? ""}
              onChange={(e) => setCompared(e.target.value)}
              options={[
                { value: "", label: "Compare with…" },
                ...items.filter((e) => e.id !== current.id && e.summary).map((e) => ({ value: e.id, label: label(e) })),
              ]}
            />
            <StatusBadge status={current.status} />
            {current.summary &&
              (["json", "csv"] as const).map((format) => (
                <Button key={format} asChild size="small">
                  <a href={buildUrl(`/evaluations/${current.id}/export`, { format })} download>
                    <Download /> {format.toUpperCase()}
                  </a>
                </Button>
              ))}
          </div>
        )}
        {current && <Results evaluation={current} />}
        {other && <Results evaluation={other} />}
      </div>
    </>
  );
}

function Results({ evaluation }: { evaluation: Evaluation }) {
  const { config, summary } = evaluation;
  if (evaluation.error) return <Failure error={new Error(evaluation.error)} />;
  if (!summary) {
    return (
      <Card title={evaluation.name}>
        {evaluation.status === "pending" ? "Waiting for a worker." : "A worker is running this benchmark."}
      </Card>
    );
  }
  const rows = config.configurations.flatMap((name) => {
    const result = summary.configurations[name];
    return result ? [{ name, result }] : [];
  });
  const categories = [...new Set(rows.flatMap((r) => Object.keys(r.result.success_by_category)))];
  // The control shows how much of REM's result comes from better retrieval rather than from sleep.
  const comparisons = [
    { label: "REM minus raw memory", gain: summary.versus_raw.rem?.task_success },
    { label: "Raw memory with REM's retrieval, minus raw memory", gain: summary.versus_raw.raw_hybrid?.task_success },
  ].flatMap(({ label, gain }) => (gain ? [{ label, gain }] : []));
  return (
    <Card
      title={evaluation.name}
      description={`${summary.dataset}, ${config.seeds.length} seeds, ${config.sessions} sessions, top-k ${config.top_k}, ${config.token_budget}-token budget. Points are means; lines are 95 % bootstrap intervals over seeds.`}
    >
      {comparisons.length > 0 && (
        <ul className="mb-4">
          {comparisons.map(({ label, gain }) => (
            <li key={label}>
              {label}: <strong>{points(gain.mean)} points</strong> of task success (95 % interval{" "}
              {points(gain.ci_low)} to {points(gain.ci_high)}).
            </li>
          ))}
        </ul>
      )}
      <div className="grid gap-x-8 gap-y-6 xl:grid-cols-2">
        {PLOTS.map((p) => (
          <IntervalPlot
            key={p.metric}
            title={p.title}
            hint={p.hint}
            format={p.format}
            max={p.max}
            rows={rows.map(({ name, result }) => ({ name, estimate: result.metrics[p.metric] }))}
          />
        ))}
      </div>
      <h3 className="mt-6 mb-2 font-medium">Task success by category</h3>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-right tabular-nums">
          <thead className="text-xs text-muted">
            <tr className="border-b border-line">
              <th className="py-1.5 text-left font-normal">Configuration</th>
              {categories.map((c) => (
                <th key={c} className="pl-3 font-normal">
                  {words(c)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ name, result }) => (
              <tr key={name} className="border-b border-line last:border-0">
                <th scope="row" className="py-1.5 text-left font-normal" title={result.description}>
                  {words(name)}
                </th>
                {categories.map((c) => {
                  const value = result.success_by_category[c];
                  return <td key={c}>{value === undefined ? "–" : percent(value)}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
