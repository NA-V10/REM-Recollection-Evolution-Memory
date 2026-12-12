"use client";

import "@xyflow/react/dist/style.css";

import dagre from "@dagrejs/dagre";
import { Background, Controls, type Edge, Handle, type Node, type NodeProps, Position, ReactFlow } from "@xyflow/react";
import { AlertTriangle } from "lucide-react";
import { useMemo, useState } from "react";

import { MemorySheet } from "@/components/memory-sheet";
import { PageHeader } from "@/components/page-header";
import { Empty, Loaded } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/form";
import { useApi } from "@/lib/api";
import { cn, KIND_COLOR, words } from "@/lib/format";
import type { Graph, GraphNode } from "@/lib/types";

const KINDS = ["semantic", "procedural", "episodic", "entity"] as const;
const WIDTH = 200;
const HEIGHT = 58;

type MemoryNode = Node<{ node: GraphNode }, "memory">;

function NodeCard({ data: { node }, selected }: NodeProps<MemoryNode>) {
  return (
    <div
      title={node.label}
      style={{ width: WIDTH, borderLeftColor: KIND_COLOR[node.kind] }}
      className={cn(
        "rounded-md border border-l-4 border-line bg-surface px-2 py-1.5 text-left text-xs",
        node.kind === "entity" && "rounded-full",
        selected && "ring-2 ring-ink",
      )}
    >
      <Handle type="target" position={Position.Left} className="invisible" />
      <p className="text-[10px] text-muted">{words(node.kind)}</p>
      <p className="line-clamp-2">
        {node.conflicted && <AlertTriangle aria-label="Conflict" className="mr-1 inline size-3 text-warning" />}
        {node.label}
      </p>
      <Handle type="source" position={Position.Right} className="invisible" />
    </div>
  );
}

const nodeTypes = { memory: NodeCard };

function arrange(graph: Graph, kinds: Set<string>, relation: string) {
  const edges = graph.edges.filter((e) => !relation || e.type === relation);
  const linked = new Set(edges.flatMap((e) => [e.source, e.target]));
  const shown = graph.nodes.filter((n) => kinds.has(n.kind) && (!relation || linked.has(n.id)));
  const ids = new Set(shown.map((n) => n.id));
  const kept = edges.filter((e) => ids.has(e.source) && ids.has(e.target));

  const layout = new dagre.graphlib.Graph().setDefaultEdgeLabel(() => ({}));
  layout.setGraph({ rankdir: "LR", nodesep: 14, ranksep: 120 });
  shown.forEach((n) => layout.setNode(n.id, { width: WIDTH, height: HEIGHT }));
  kept.forEach((e) => layout.setEdge(e.source, e.target));
  dagre.layout(layout);

  const nodes: MemoryNode[] = shown.map((node) => {
    const { x, y } = layout.node(node.id);
    return { id: node.id, type: "memory", position: { x: x - WIDTH / 2, y: y - HEIGHT / 2 }, data: { node } };
  });
  const lines: Edge[] = kept.map((e) => ({
    id: `${e.source}-${e.target}-${e.type}`,
    source: e.source,
    target: e.target,
    label: e.type === "contradicts" || e.type === "supersedes" ? words(e.type) : undefined,
    labelStyle: { fill: "var(--color-ink)" },
    labelBgStyle: { fill: "var(--color-page)" },
    style: {
      stroke: e.type === "contradicts" ? "var(--color-critical)" : "var(--color-muted)",
      strokeOpacity: e.type === "contradicts" ? 1 : 0.25 + 0.5 * e.weight,
      strokeDasharray: e.is_hypothesis ? "5 4" : undefined,
    },
  }));
  return { nodes, edges: lines };
}

export default function GraphPage() {
  const [kinds, setKinds] = useState<Set<string>>(new Set(KINDS));
  const [relation, setRelation] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const graph = useApi<Graph>("/graph", { limit: 150 });
  const view = useMemo(() => graph.data && arrange(graph.data, kinds, relation), [graph.data, kinds, relation]);
  const relations = [...new Set(graph.data?.edges.map((e) => e.type))].sort();

  function toggle(kind: string) {
    const next = new Set(kinds);
    if (!next.delete(kind)) next.add(kind);
    setKinds(next);
  }

  return (
    <div className="flex h-[calc(100dvh-3rem)] min-h-[480px] flex-col">
      <PageHeader title="Graph">
        {KINDS.map((kind) => (
          <Button
            key={kind}
            size="small"
            aria-pressed={kinds.has(kind)}
            className={cn(!kinds.has(kind) && "text-muted line-through")}
            onClick={() => toggle(kind)}
          >
            <span className="size-2 rounded-full" style={{ background: KIND_COLOR[kind] }} />
            {words(kind)}
          </Button>
        ))}
        <Select
          aria-label="Relationship"
          value={relation}
          onChange={(e) => setRelation(e.target.value)}
          options={[{ value: "", label: "All relationships" }, ...relations.map((r) => ({ value: r, label: words(r) }))]}
        />
      </PageHeader>
      <div className="min-h-0 flex-1 overflow-hidden rounded-lg border border-line">
        <Loaded
          result={graph}
          isEmpty={(g) => g.nodes.length === 0}
          empty={<Empty title="No memories to draw">Record experiences and run a sleep cycle first.</Empty>}
        >
          {() =>
            view?.nodes.length ? (
              <ReactFlow
                key={`${[...kinds].join()}-${relation}`}
                nodes={view.nodes}
                edges={view.edges}
                nodeTypes={nodeTypes}
                fitView
                minZoom={0.05}
                nodesDraggable={false}
                nodesConnectable={false}
                onNodeClick={(_, n) => n.data.node.kind !== "entity" && setSelected(n.id)}
              >
                <Background color="var(--color-line)" />
                <Controls showInteractive={false} />
              </ReactFlow>
            ) : (
              <Empty title="Nothing matches these filters" />
            )
          }
        </Loaded>
      </div>
      <p className="mt-2 text-xs text-muted">
        Red lines are contradictions. Dashed lines are hypotheses, not established causes.
        {graph.data?.truncated && " Only part of the graph is shown."}
      </p>
      <MemorySheet memoryId={selected} onSelect={setSelected} />
    </div>
  );
}
