export type MemoryType = "episodic" | "semantic" | "procedural";
export type MemoryState = "provisional" | "developing" | "stable" | "archived";
export type Status = "pending" | "running" | "completed" | "failed" | "cancelled";

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface Agent {
  agent_id: string;
  name: string;
  created_at: string;
  last_active_at: string | null;
}

export interface Memory {
  id: string;
  memory_type: MemoryType;
  state: MemoryState;
  content: string;
  claim_key: string | null;
  claim_value: string | null;
  confidence: number;
  importance: number;
  protected: boolean;
  conflicted: boolean;
  is_hypothesis: boolean;
  source: string;
  version: number;
  access_count: number;
  observed_at: string;
  created_at: string;
  updated_at: string;
}

export interface Experience {
  id: string;
  session_id: string;
  event_type: string;
  content: string;
  outcome: string | null;
  occurred_at: string;
}

export interface MemoryDetail extends Memory {
  evidence: { experience: Experience; stance: "supports" | "contradicts" | "historical" }[];
  related: {
    memory_id: string;
    type: string;
    direction: "in" | "out";
    weight: number;
    is_hypothesis: boolean;
    basis: string | null;
    content: string | null;
  }[];
  entities: string[];
}

export interface Version {
  memory_id: string;
  version: number;
  change_type: string;
  content: string;
  claim_value: string | null;
  confidence: number;
  state: MemoryState;
  reason: string;
  actor: string;
  cycle_id: string | null;
  created_at: string;
}

export interface Overview {
  experiences: number;
  pending_experiences: number;
  active_memories: number;
  archived_memories: number;
  consolidated_memories: number;
  conflicted_memories: number;
  pending_proposals: number;
  active_cycles: number;
  by_type: Record<MemoryType, number>;
  by_state: Record<MemoryState, number>;
  growth: ({ date: string } & Record<MemoryType, number>)[];
  recent: Version[];
}

export interface CycleMetrics {
  experiences: number;
  created: number;
  updated: number;
  archived: number;
  linked: number;
  proposed: number;
  duration_ms: number;
  llm_calls: number;
  llm_tokens: number;
  llm_cost_usd: number;
}

export interface Cycle {
  id: string;
  status: Status;
  trigger: string;
  attempt: number;
  current_stage: string | null;
  cancel_requested: boolean;
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
  metrics: Partial<CycleMetrics>;
  errors: { attempt: number; error: string; retrying: boolean }[];
}

export interface Stage {
  stage: string;
  position: number;
  attempt: number;
  status: Status;
  started_at: string;
  duration_ms: number | null;
  metrics: Record<string, unknown>;
  error: string | null;
}

export interface CycleDetail extends Cycle {
  report: { warnings: string[]; rejected: string[] } | null;
  stages: Stage[];
  experience_ids: string[];
  changes: Version[];
}

export interface Proposal {
  id: string;
  memory_id: string;
  status: "pending" | "approved" | "rejected";
  current_content: string;
  proposed_content: string;
  reason: string;
  evidence_ids: string[];
  created_at: string;
  decided_at: string | null;
  decided_by: string | null;
}

export interface GraphNode {
  id: string;
  kind: MemoryType | "entity";
  label: string;
  state: MemoryState | null;
  confidence: number | null;
  conflicted: boolean;
  protected: boolean;
}

export interface GraphEdge {
  source: string;
  target: string;
  type: string;
  weight: number;
  is_hypothesis: boolean;
  basis: string | null;
}

export interface Graph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  truncated: boolean;
}

export interface Estimate {
  mean: number;
  stdev: number;
  ci_low: number;
  ci_high: number;
  n: number;
}

export interface Evaluation {
  id: string;
  name: string;
  status: Status;
  config: { seeds: number[]; configurations: string[]; sessions: number; top_k: number; token_budget: number };
  summary: {
    dataset: string;
    configurations: Record<
      string,
      {
        description: string;
        metrics: Record<string, Estimate>;
        success_by_category: Record<string, number>;
        storage_growth: number[];
      }
    >;
    versus_raw: Record<string, Record<string, Estimate>>;
  } | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export type ConfigValue = string | number | boolean | null | string[];

export interface Config {
  version: number;
  config: Record<string, Record<string, ConfigValue>>;
  models: { reflector: string; llm_model: string | null; embedding_model: string };
}
