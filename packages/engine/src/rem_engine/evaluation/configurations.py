"""Benchmark configurations: three main agents, one control and the ablations."""

from typing import Any

from pydantic import BaseModel

from rem_engine.core.config import AgentConfig

_PLAIN_RETRIEVAL: dict[str, Any] = {
    "strategy": "dense",
    "recency_alpha": 0,
    "importance_alpha": 0,
    "confidence_alpha": 0,
    "reranker": "none",
    "collapse_evidence": False,
}


class BenchConfiguration(BaseModel):
    name: str
    description: str
    memory: bool = True
    sleeps: bool = False
    overrides: dict[str, dict[str, Any]] = {}

    def agent_config(self) -> AgentConfig:
        data = AgentConfig().model_dump()
        for section, values in self.overrides.items():
            data[section] |= values
        data["sleep"]["enabled"] = False  # the runner decides when to sleep, not the scheduler
        return AgentConfig.model_validate(data)


def _rem(name: str, description: str, **overrides: dict[str, Any]) -> BenchConfiguration:
    return BenchConfiguration(name=name, description=description, sleeps=True, overrides=overrides)


CONFIGURATIONS = {
    c.name: c
    for c in [
        BenchConfiguration(name="no_memory", description="Fresh context for every task", memory=False),
        BenchConfiguration(
            name="raw",
            description="Stores every experience; dense retrieval; never sleeps",
            overrides={"retrieval": _PLAIN_RETRIEVAL},
        ),
        BenchConfiguration(
            name="raw_hybrid", description="Control: raw memory with REM's retrieval; never sleeps"
        ),
        _rem("rem", "Full REM: sleeps after every session"),
        _rem("rem_dense", "REM with the raw baseline's retrieval", retrieval=_PLAIN_RETRIEVAL),
        _rem("rem_no_reconsolidation", "REM without conflict handling", reconsolidation={"enabled": False}),
        _rem("rem_no_maturation", "REM without state transitions", maturation={"enabled": False}),
        _rem("rem_no_forgetting", "REM without archival", forgetting={"enabled": False}),
        _rem("rem_no_association", "REM without associative links", association={"enabled": False}),
    ]
}
MAIN = ["no_memory", "raw", "raw_hybrid", "rem"]
