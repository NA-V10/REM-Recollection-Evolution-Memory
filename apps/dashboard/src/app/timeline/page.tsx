"use client";

import { useState } from "react";

import { ChangeList } from "@/components/change-list";
import { MemorySheet } from "@/components/memory-sheet";
import { usePager } from "@/components/pager";
import { PageHeader } from "@/components/page-header";
import { Empty, Loaded } from "@/components/states";
import { Card } from "@/components/ui/card";
import { Select } from "@/components/ui/form";
import { useApi } from "@/lib/api";
import { words } from "@/lib/format";
import type { Page, Version } from "@/lib/types";

const CHANGES = ["created", "edited", "matured", "reconsolidated", "conflict_flagged", "archived", "restored"];

export default function TimelinePage() {
  const [type, setType] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const pager = usePager();
  const timeline = useApi<Page<Version>>("/timeline", { change_type: type, limit: 50, cursor: pager.cursor });
  return (
    <>
      <PageHeader title="Timeline">
        <Select
          aria-label="Change"
          value={type}
          onChange={(e) => {
            setType(e.target.value);
            pager.reset();
          }}
          options={[{ value: "", label: "All changes" }, ...CHANGES.map((c) => ({ value: c, label: words(c) }))]}
        />
      </PageHeader>
      <Card>
        <Loaded
          result={timeline}
          isEmpty={(page) => page.items.length === 0}
          empty={<Empty title="No changes recorded" />}
        >
          {(page) => (
            <>
              <ChangeList changes={page.items} onSelect={setSelected} />
              {pager.controls(page.next_cursor)}
            </>
          )}
        </Loaded>
      </Card>
      <MemorySheet memoryId={selected} onSelect={setSelected} />
    </>
  );
}
