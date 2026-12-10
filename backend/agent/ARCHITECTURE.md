# ARYA Orchestration Architecture

This matches the interactive HTML diagram **ARYA · Orchestration Flow**.

## High-level flow

```
Chat Input
    │
    ▼
┌─────────────────────┐
│   Agent Router      │  embed(user query)  vs  agent description vectors
│   (embeddings)      │  threshold (default 0.30)
└─────────┬───────────┘
          │ only agents that pass
          ▼
┌─────────────────────┐
│  Orchestrator       │  system prompt lists only selected agents
│  (Arya)             │  single tool: call_agent(agent_name, request)
└─────────┬───────────┘
          │ when call_agent is invoked
          ▼
┌─────────────────────┐
│   Tool Router       │  embed(request)  vs  that agent's tool vectors
│  (embeddings)      │  top 7 tools by similarity
└─────────┬───────────┘
          │ only tools that pass
          ▼
┌─────────────────────┐
│  Specialist Agent   │  isolated context = request + filtered tools
│  (google_cloud /    │  runs through Brain
│   machine /         │  returns structured {status, summary, artifacts, …}
│   self_update / …)  │
└─────────┬───────────┘
          │ structured report back to Arya
          ▼
     Arya makes one final-answer call using the user goal and specialist report
          │
          ▼
     User Screen
```

The default live flow is one Arya delegation call, the specialist's tool-use
call(s) and report, then one Arya final-answer call. Both Arya calls receive
the complete prior user/assistant conversation and current request. The final
call also contains the assistant's `call_agent` tool call and its exact
specialist-result tool message. Specialist user messages contain exactly the
`call_agent` request. The older DAG planner/replanner flow is available only
by setting `ARYA_ORCH_VERSION=v2` explicitly. The default remains
`ARYA_ORCH_VERSION=v1`; set it explicitly to select the single-pass specialist
orchestration path.

All LLM calls (Arya + specialists) go through **Brain** → `call_api` → `api_caller`:

- size-ranked active routes
- waiting policy (`normal` / `run_anyhow`)
- failures.csv lookup first
- Laya loaded **only** on a CSV miss, then the answer is saved as a new row

## New modules

| File | Role |
|------|------|
| `backend/agent/routers.py` | Agent Router + Tool Router (deterministic embeddings for now) |
| `backend/agent/orchestrator.py` | Full orchestration loop matching the HTML |
| `backend/agent/multi_agent.py` | Thin compatibility shim → orchestrator |

## How to call

```python
from backend.agent.orchestrator import call_orchestrator

result = call_orchestrator(
    "Download the Agent profile folder from Drive and copy it to Desktop/profiles",
    agent_threshold=0.55,
    tool_top_k=7,
    verbose=True,
)
```

## Remaining work / known gaps

1. **Real embeddings** – replace the hash-based `embed()` in `routers.py` with sentence-transformers / OpenAI embeddings for production accuracy.
2. **failures.csv** – the HTML visualises an explicit CSV table; the current `api_caller` uses an in-code static parser + optional Laya. Adding a persistent CSV that Laya writes into would complete the picture.
3. **Tool descriptions** – Tool Router quality improves when every tool has a rich description in the registry.
4. **Package layout** – the original files lived flat under `attachments/`. The new code lives under `artifacts/backend/…`. Wire the real project’s import paths accordingly.
5. **single_agent.py** – still useful as a low-level tool-calling loop; the orchestrator no longer depends on it for specialists (it has its own isolated runner).

## Fixed / enforced rules

- Arya (`assistant` profile) is forced to have an empty tool list and cannot be assigned operational tools.
- Specialists receive only the tools the Tool Router selected for that specific request.
- Machine handles host-laptop tasks with terminal, PowerShell, and read/list filesystem tools; command execution remains approval-gated.
- Self Update receives repository-root-scoped file, search, validation, and read-only Git tools only.
- Structured specialist responses (`status`, `summary`, `artifacts`, `error`, `steps_used`) make verification reliable for the orchestrator.
