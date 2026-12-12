"use client";

import { Moon } from "lucide-react";
import { useState } from "react";

import { send } from "@/lib/api";
import type { Cycle } from "@/lib/types";

import { useAgent } from "./agent-provider";
import { Button } from "./ui/button";

export function SleepButton({ onChange }: { onChange?: (cycle: Cycle) => void }) {
  const { agent } = useAgent();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setBusy(true);
    setError(null);
    try {
      onChange?.(await send<Cycle>("POST", "/sleep", {}, agent));
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      {error && (
        <span role="alert" className="text-sm text-muted">
          {error}
        </span>
      )}
      <Button variant="primary" onClick={start} disabled={!agent || busy}>
        <Moon />
        Start sleep
      </Button>
    </>
  );
}
