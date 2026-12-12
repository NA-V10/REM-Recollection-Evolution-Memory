"use client";

import { Check, X } from "lucide-react";
import { useState } from "react";

import { useAgent } from "@/components/agent-provider";
import { PageHeader } from "@/components/page-header";
import { Empty, Failure, Loaded } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { send, useApi } from "@/lib/api";
import { dateTime, words } from "@/lib/format";
import type { Page, Proposal } from "@/lib/types";

export default function ApprovalsPage() {
  const { agent } = useAgent();
  const proposals = useApi<Page<Proposal>>("/proposals", {}, { refreshInterval: 10_000 });
  const [error, setError] = useState<Error | null>(null);

  async function decide(id: string, decision: "approve" | "reject") {
    setError(null);
    try {
      await send("POST", `/proposals/${id}/${decision}`, {}, agent);
      await proposals.mutate();
    } catch (cause) {
      setError(cause as Error);
    }
  }

  return (
    <>
      <PageHeader title="Approvals" />
      {error && <Failure error={error} />}
      <Loaded
        result={proposals}
        isEmpty={(page) => page.items.length === 0}
        empty={
          <Card>
            <Empty title="Nothing to review">
              When new evidence contradicts a protected memory, sleep asks here instead of changing it.
            </Empty>
          </Card>
        }
      >
        {(page) => (
          <ul className="space-y-3">
            {page.items.map((p) => (
              <li key={p.id}>
                <Card title={p.reason} description={`${dateTime(p.created_at)}, evidence: ${p.evidence_ids.length}`}>
                  <div className="grid gap-3 md:grid-cols-2">
                    <div>
                      <p className="text-xs text-muted">Current</p>
                      <p>{p.current_content}</p>
                    </div>
                    <div>
                      <p className="text-xs text-muted">Proposed</p>
                      <p>{p.proposed_content}</p>
                    </div>
                  </div>
                  <div className="mt-4 flex gap-2">
                    {p.status === "pending" ? (
                      <>
                        <Button variant="primary" onClick={() => decide(p.id, "approve")}>
                          <Check /> Approve
                        </Button>
                        <Button onClick={() => decide(p.id, "reject")}>
                          <X /> Reject
                        </Button>
                      </>
                    ) : (
                      <Badge>{words(p.status)}</Badge>
                    )}
                  </div>
                </Card>
              </li>
            ))}
          </ul>
        )}
      </Loaded>
    </>
  );
}
