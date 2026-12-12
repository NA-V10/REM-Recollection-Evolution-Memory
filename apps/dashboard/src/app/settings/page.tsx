"use client";

import { useState } from "react";

import { useAgent } from "@/components/agent-provider";
import { PageHeader } from "@/components/page-header";
import { Failure, Loaded } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/form";
import { send, useApi } from "@/lib/api";
import { words } from "@/lib/format";
import type { Config, ConfigValue } from "@/lib/types";

const SECTIONS: Record<string, string> = {
  sleep: "When sleep starts, and how much it processes. Leave a trigger empty to turn it off.",
  consolidation: "What counts as a duplicate, and how sure REM must be to store knowledge.",
  reconsolidation: "How contradicting evidence changes a memory.",
  maturation: "How many independent sessions a memory needs to mature.",
  forgetting: "When low-value episodes are archived. Nothing is deleted.",
  association: "How memories are linked.",
  retrieval: "How recall scores and selects memories.",
  governance: "Which memories are protected from automatic change.",
  models: "Which reflector and model this agent uses.",
  encoding: "Which events become episodic memories.",
};

export default function SettingsPage() {
  const { agent } = useAgent();
  const config = useApi<Config>("/config");
  return (
    <>
      <PageHeader title="Configuration" />
      <Loaded result={config}>
        {(c) => (
          <div className="space-y-4">
            <Card title="Models in use">
              <p>Reflection: {c.models.reflector === "llm" ? c.models.llm_model : "rule-based"}</p>
              <p>Embeddings: {c.models.embedding_model}</p>
            </Card>
            <div className="grid items-start gap-4 xl:grid-cols-2">
              {Object.keys(SECTIONS).map((name) => (
                <Section
                  key={`${agent}-${name}-${c.version}`}
                  name={name}
                  values={c.config[name] ?? {}}
                  onSaved={(next) => config.mutate(next, { revalidate: false })}
                />
              ))}
            </div>
          </div>
        )}
      </Loaded>
    </>
  );
}

interface SectionProps {
  name: string;
  values: Record<string, ConfigValue>;
  onSaved: (config: Config) => void;
}

function Section({ name, values, onSaved }: SectionProps) {
  const { agent } = useAgent();
  const [draft, setDraft] = useState(values);
  const [error, setError] = useState<Error | null>(null);
  const [busy, setBusy] = useState(false);
  const changed = Object.fromEntries(
    Object.entries(draft).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(values[k])),
  );

  async function save() {
    setBusy(true);
    setError(null);
    try {
      onSaved(await send<Config>("PATCH", "/config", { [name]: changed }, agent));
    } catch (cause) {
      setError(cause as Error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title={words(name)} description={SECTIONS[name]}>
      <div className="space-y-2">
        {Object.entries(draft).map(([key, value]) => (
          <Field
            key={key}
            path={`${name}.${key}`}
            label={words(key)}
            value={value}
            onChange={(next) => setDraft({ ...draft, [key]: next })}
          />
        ))}
      </div>
      {error && (
        <div className="mt-3">
          <Failure error={error} />
        </div>
      )}
      {Object.keys(changed).length > 0 && (
        <div className="mt-3 flex gap-2">
          <Button variant="primary" disabled={busy} onClick={save}>
            Save
          </Button>
          <Button onClick={() => setDraft(values)}>Discard</Button>
        </div>
      )}
    </Card>
  );
}

const CHOICES: Record<string, string[]> = {
  "retrieval.strategy": ["hybrid", "dense", "bm25"],
  "retrieval.reranker": ["mmr", "none"],
  "retrieval.query_expansion": ["none", "feedback"],
  "models.reflector": ["auto", "llm", "rules"],
};
const LISTS: Record<string, string[]> = {
  "governance.protected_types": ["episodic", "semantic", "procedural"],
  "encoding.event_types": [
    "user_message",
    "agent_response",
    "tool_call",
    "tool_output",
    "decision",
    "trajectory",
    "task_outcome",
    "feedback",
    "observation",
  ],
};
const TEXT = new Set(["models.llm_model"]);

interface FieldProps {
  path: string;
  label: string;
  value: ConfigValue;
  onChange: (value: ConfigValue) => void;
}

function Field({ path, label, value, onChange }: FieldProps) {
  if (Array.isArray(value)) {
    return (
      <fieldset>
        <legend className="mb-1">{label}</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {(LISTS[path] ?? value).map((item) => (
            <label key={item} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={value.includes(item)}
                onChange={(e) => onChange(e.target.checked ? [...value, item] : value.filter((x) => x !== item))}
              />
              {words(item)}
            </label>
          ))}
        </div>
      </fieldset>
    );
  }
  return (
    <label className="flex items-center justify-between gap-4">
      {label}
      {typeof value === "boolean" ? (
        <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
      ) : CHOICES[path] ? (
        <Select
          className="w-32"
          value={String(value)}
          onChange={(e) => onChange(e.target.value)}
          options={CHOICES[path].map((c) => ({ value: c, label: words(c) }))}
        />
      ) : TEXT.has(path) ? (
        <Input
          className="w-48"
          placeholder="Server default"
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value || null)}
        />
      ) : (
        <Input
          type="number"
          step="any"
          className="w-32 text-right"
          placeholder="Off"
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value === "" ? null : e.target.valueAsNumber)}
        />
      )}
    </label>
  );
}
