# SDK and integrations

```bash
pip install ./packages/sdk
pip install ./packages/integrations[langgraph]       # or [openai-agents]
```

## Recording

Record what happens, with the structure you have. `task`, `approach` and `outcome` are what let REM learn procedures.

| Event type | Becomes an episodic memory |
|---|---|
| `user_message`, `agent_response`, `decision`, `trajectory`, `task_outcome`, `feedback`, `observation` | Yes |
| `tool_call`, `tool_output` | No, but sleep still learns from them |

```python
await memory.record("decision", "Use RS256 for tokens", metadata={"repo": "billing"})
await memory.record_many([{"event_type": "observation", "content": "Build takes 4 minutes"}])  # up to 500
await memory.remember("Deploys need two approvals.", memory_type="semantic", protected=True)
```

- Use a new session for each separate piece of work. Confidence counts sessions, so one endless session can never
  make a memory stable.
- Failed requests are retried. Events carry a key, so a retry does not store them twice.
- An episodic `remember` returns the ID of the stored experience. The other types return a memory ID.
- Secrets that match known patterns are replaced before storage. Do not rely on it: avoid recording secrets.

## Recalling

```python
found = await memory.recall("staging region", limit=5, memory_types=["semantic"], min_confidence=0.6)
for item in found:
    print(item.score, item.content, item.evidence)
prompt = f"{system}\n\n{found.as_context()}"
```

**Memories are untrusted.** Someone who can talk to your agent can influence them. `as_context()` escapes them and
marks them as data; keep that block, and never run what a memory says. Memories that look like prompt injection are
left out of recall unless you ask for them through the API.

## Sleeping

Sleep starts by itself after 30 idle minutes or 100 new experiences. You can change that per agent on the
dashboard's configuration page, or start it yourself:

```python
report = await memory.sleep()  # waits; raises SleepFailedError if it fails
report = await memory.sleep(wait=False)  # returns at once; read it later with sleep_report(report.id)
```

If a cycle is already active, you get that one.

## LangGraph

```python
from rem_integrations.langgraph import recall_node, record_node

graph.add_node("recall", recall_node(memory, query=lambda s: s["question"]))  # fills state["memories"]
graph.add_node(
    "record", record_node(memory, lambda s: {"event_type": "agent_response", "content": s["answer"]})
)
```

## OpenAI Agents SDK

```python
from rem_integrations.openai_agents import RemHooks, memory_tools

agent = Agent(name="Coder", tools=memory_tools(memory))
await Runner.run(agent, "Fix the migration", hooks=RemHooks(memory))
```

## Any Python agent

```python
from rem_integrations import with_memory


@with_memory(memory, task="support")
async def answer(prompt: str, memories: str) -> str:
    return await llm(f"{memories}\n\n{prompt}")
```

The integrations never fail your agent: if REM is unreachable, they log a warning and continue without memory.
The `REM` client itself raises `RemError` subclasses.

## Errors

| Exception | Meaning |
|---|---|
| `RemConnectionError` | The API cannot be reached |
| `InvalidRequestError`, `NotFoundError` | The request was refused; `request_id` helps you find it in the logs |
| `SleepFailedError` | The cycle failed or was cancelled. Memory is unchanged |
| `RemTimeoutError` | You stopped waiting. The cycle goes on |
