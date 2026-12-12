"""OpenAI Agents SDK: memory tools and automatic capture.

Example::

    agent = Agent(name="Coder", tools=memory_tools(memory))
    await Runner.run(agent, "Fix the migration", hooks=RemHooks(memory))
"""

from typing import Any

from agents import RunHooks, Tool, function_tool

from rem import REM
from rem_integrations.generic import recall_context, record_safely


def memory_tools(memory: REM, limit: int = 5) -> list[Tool]:
    """Tools that let the model search its memory and save to it."""

    @function_tool
    async def recall_memory(query: str) -> str:
        """Search notes from past sessions for anything relevant to the query."""
        return await recall_context(memory, query, limit) or "No relevant memories."

    @function_tool
    async def save_memory(content: str) -> str:
        """Save one fact or lesson that will be useful in future sessions."""
        await record_safely(memory, "observation", content)
        return "Saved."

    return [recall_memory, save_memory]


class RemHooks(RunHooks[Any]):
    """Records tool results and final answers of a run."""

    def __init__(self, memory: REM, *, max_chars: int = 4_000) -> None:
        self.memory, self.max_chars = memory, max_chars

    async def on_tool_end(self, context: Any, agent: Any, tool: Any, result: object) -> None:
        if tool.name in ("recall_memory", "save_memory"):
            return  # recording recalled text would feed memory back into itself
        text = f"{tool.name}: {result}"[: self.max_chars]
        await record_safely(self.memory, "tool_output", text, source=f"tool:{tool.name}"[:100])

    async def on_agent_end(self, context: Any, agent: Any, output: Any) -> None:
        await record_safely(self.memory, "agent_response", str(output)[: self.max_chars])
