"use client";

import { useState } from "react";

import { Button } from "./ui/button";

/** Cursor paging that can go back. Call `reset` when a filter changes. */
export function usePager() {
  const [trail, setTrail] = useState<string[]>([]);
  return {
    cursor: trail.at(-1),
    reset: () => setTrail([]),
    controls: (next: string | null | undefined) =>
      (trail.length > 0 || next) && (
        <div className="mt-3 flex justify-end gap-2">
          <Button size="small" disabled={!trail.length} onClick={() => setTrail(trail.slice(0, -1))}>
            Newer
          </Button>
          <Button size="small" disabled={!next} onClick={() => next && setTrail([...trail, next])}>
            Older
          </Button>
        </div>
      ),
  };
}
