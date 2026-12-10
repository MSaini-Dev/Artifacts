# Brain Studio (Arya) vs Hermes Agent

**Reviewed:** 2026-12-04  
**Brain Studio:** current worktree in this repository  
**Hermes:** `C:\Users\dell\AppData\Local\hermes\hermes-agent`, checkout `8fc0374447` (2026-11-23)

## Bottom line

You are right: counting integrations or bundled tools does not measure how well an agent works on a task. This revision scores the **internal task-execution architecture**: context handling, memory, decomposition, tool routing, recovery, and how easily an agent can be configured.

On the inspected current code, Hermes has the stronger ready-to-run execution loop, especially for long sessions and cross-session continuity. Arya has a promising, highly configurable multi-agent framework, but its strongest planner is opt-in and its current default route has important context/routing gaps. Your Google Workspace profiles and prompts are still experimental, so they are not treated as finalized agent quality.

## Internal execution score

This is a **rough architecture-readiness rating of the current code**, not a benchmark of successful task outcomes. It does not award points for the number of bundled services, channels, or tools. The Arya score assumes the current default `assistant` path (`ARYA_ORCH_VERSION=v1`); the opt-in v2 planner improves decomposition, but does not remove the context-window or long-term-memory gaps.

| Internal capability | Weight | Hermes | Arya / Brain Studio |
|---|---:|---:|---:|
| Context-window management | 25% | 9.5 | 5.0 |
| Memory and continuity between sessions | 20% | 8.0 | 4.5 |
| Task decomposition and orchestration | 20% | 8.5 | 7.5 |
| Tool selection and execution path | 15% | 8.2 | 6.5 |
| Failure recovery and resumption | 10% | 8.5 | 6.5 |
| Configure/add agents without changing core code | 10% | 8.2 | 9.0 |
| **Weighted architecture-readiness score** | **100%** | **8.6/10** | **6.2/10** |

These are comparative judgments from code inspection, not probabilities of task success. Actual performance needs a matched-model, matched-tool benchmark; the unfinished Arya prompts and specialist configurations should be finalized before that benchmark.

## What happens internally when you give each agent a task?

| Stage | Hermes Agent | Current Arya / Brain Studio |
|---|---|---|
| Context window | The default context engine tracks provider usage, checks token pressure before calls, prunes old tool results, and summarizes older turns while preserving a protected head and recent tail. Compression has fallback and failure-cooldown paths. | The standalone `single_agent` loop summarizes older turns after its six-turn retention window. However, the normal `assistant` orchestration path uses `_run_specialist`, which starts with the specialist request and appends tool turns without calling that trim helper. Chat history supplied to the coordinator is reconstructed from all prior interactions, with no token-budget compaction visible in that route. This is the largest current long-task weakness. |
| Long-term memory | Has a memory-provider lifecycle for prefetching recalled context and syncing completed turns, plus searchable persisted sessions. Which recall is active depends on memory configuration/provider. | Conversation logs provide same-conversation history, and the optional v2 planner has a per-run Blackboard. I did not find automatic persistent personal-memory recall across separate tasks in Arya’s default route. A `MemoryItem` type exists in the Brain layer, but that alone does not provide a persistent memory lifecycle. |
| Planning | The primary agent runs a tool loop and can delegate isolated subtasks/subagents. | Default v1 routes to a specialist and runs its bounded tool loop. The v2 planner can create a DAG, run independent steps concurrently, retry/replan failures, check acceptance criteria, and synthesize results—but it is opt-in (`ARYA_ORCH_VERSION=v2`), not the documented default. |
| Tool choice | Uses configured toolsets and a tool-search/extension path; delegated agents receive scoped tools. | Tools are filtered by the agent profile and ranked for the task. The current default embedder is a hashed bag-of-words; provider embeddings are optional, and errors fall back to the hash embedder. This is deterministic, but weaker at semantic matching than a well-configured semantic router. |
| Result verification | The loop sees tool results and can continue, delegate, or use context-recovery mechanisms. | The v2 path has explicit acceptance-criteria verification. The v1 specialist must return structured status/artifacts, but does not have the same explicit per-step acceptance verification. |
| Failure recovery | Includes context overflow/compression recovery, provider routing/fallback, and subagent control. | The LLM layer has provider/key failover. The v2 scheduler retries and replans within the active run. The default v1 max-turn continuation relies on conversation history rather than a durable execution checkpoint; an interrupted run is not yet a guaranteed exact resume. |
| Dynamic configuration | Skills, toolsets, MCP, and plugins let users extend behavior; some extensions require installing/configuring a provider/plugin. | Agent profiles can be created/edited with a system prompt and tool assignments through the app/API. A new profile using existing tools does not require changing the orchestrator. New tools can be added through the tool-creation path, but that creates a Python tool module; it is dynamic at the application level, not “new capability without implementing any tool code.” |

### What the score means for your dynamic approach

Your profile-based approach is a real architectural advantage: you can create a specialist, assign its prompt and existing tools, and route tasks to it without hard-coding that specialist into the coordinator. That earns Arya the higher configurability score.

That flexibility is not yet the same as reliable performance. A newly created agent still depends on good instructions, the right tools being assigned, tool selection working, sufficient context, and verification/recovery. The current default hash-based router and missing context compaction in the v1 specialist loop can limit a well-configured agent. Rebuilding the agents/prompts will improve the specialist layer, but it will not by itself add token-aware context management or persistent long-term memory.

## A fair task-performance benchmark to run next

After the new specialist prompts and tool assignments are ready, compare both systems with the **same model, tool schemas, task inputs, and execution limits**. Give each the tools needed for the task so the test measures reasoning/runtime rather than which project shipped a particular integration.

Use a small fixed suite covering:

1. **Long-context task:** introduce important facts early, perform a multi-step task, then require those facts in the final action.
2. **Cross-session memory:** teach a preference/fact in one session and ask for it in a fresh session.
3. **Planning and dependencies:** provide a task with independent steps and steps that depend on earlier outputs; check whether work is ordered or parallelized correctly.
4. **Tool selection:** use requests where several similar tools exist; score the selected tool and exact arguments.
5. **Failure recovery:** inject one transient tool failure, one authentication/approval block, and one turn-limit stop; check for safe retry, truthful status, and no duplicate side effects.
6. **Dynamic-agent test:** create a new specialist using existing tools and a prompt, without editing the coordinator; measure whether it can handle a previously unseen task in that domain.

Record task completion against explicit acceptance criteria, incorrect/duplicate tool calls, retention of required facts, recovery behavior, unsupported claims, and token/API cost. Run each task several times; source inspection alone cannot establish real-world success rate.

## Feature differences that are not used in the score

The following inventory is included for completeness, but **channel count, tool count, and bundled service coverage do not affect the internal-execution score above**.

| Area | Hermes Agent | Brain Studio / Arya |
|---|---|---|
| User interfaces | Terminal UI/CLI and a messaging gateway for Telegram, Discord, Slack, WhatsApp, and Signal. | React/Vite chat and workflow UI, plus the separate Mesh service. |
| Bundled tools and extensions | README documents 40+ tools, toolsets, skills, MCP servers, and a plugin system. | Project tool registry and agent-specific tool assignment, with Google Workspace, machine, browser, research, and self-update tools. The README documents 31 Google Workspace tools; raw totals are not directly comparable. |
| Scheduling | Persistent cron jobs, including delivery of results to messaging platforms. | `Scheduler` dispatches DAG steps during a run; I did not find an equivalent persistent recurring-job service in the Brain Studio agent path. |
| Execution environments | README lists local, Docker, SSH, Modal, Daytona, and Vercel Sandbox terminal backends, with plugin backends available. | Local host terminal/PowerShell and machine tools, plus project Mesh/peer communication. |
| Provider handling | Provider/plugin ecosystem, model switching, and custom OpenAI-compatible endpoints. | Database-managed providers, models, and keys with failover/cooldowns and API-call logging. Groq is present in the default provider seed. |
| Safety and visibility | Command approval, pairing, and isolated execution options are documented. | Central tool gateway, risk classification, approval flow, audit logging, undo support, scoped specialist tools, and visible run/tool activity. The current Chat code includes approval cards; the README’s statement that the UI has no approval dialog appears stale. |
| Voice | Voice messages are integrated with gateway platforms and configurable transcription providers. | A Voice Playground supports transcription and spoken replies; it is a separate UI flow rather than the same cross-platform messaging experience. |

## Features Hermes has that I did not find built into Brain Studio

These are “not found as a built-in feature in the inspected project,” not claims that Brain Studio could never support them. They are not scoring inputs:

1. **Multi-platform messaging gateway** — use one agent through several chat platforms, with shared conversation commands and continuity.
2. **Persistent, user-oriented memory and a learning loop** — long-term profiles, recall across sessions, and agent-managed skills that can be created or refined.
3. **Recurring cron automations with delivery** — scheduled work that can run unattended and send its results to a platform.
4. **MCP server integration** — a standard way to connect external tool servers without writing each integration directly into Brain Studio.
5. **A broader execution-backend menu** — Docker, SSH, Modal, Daytona, and Vercel Sandbox in addition to local execution.
6. **A mature terminal-first interaction surface** — Hermes TUI/CLI, slash commands, streaming tool output, and interrupt/redirect workflows.
7. **A larger provider/plugin ecosystem** — provider profiles and extensions are designed to be discovered and added as plugins.

Brain Studio’s v2 DAG planner does provide parallel work and retries, so “parallel agents” is **not** a Hermes-only capability. The difference is in how available and context-aware the path is: the Brain architecture documentation says the DAG planner is opt-in while its default v1 path is simpler.

## Brain Studio strengths that Hermes does not appear to provide in the same built-in form

1. **Dedicated Google Workspace agent/tool suite** for Drive, Gmail, Sheets, Tasks, and related authenticated operations, including a project-specific reconnect flow.
2. **Purpose-built Windows-machine workflows** through the Machine specialist, with local filesystem, terminal, process, and system tools.
3. **A project-specific React dashboard** combining agent profiles, provider/model/key management, conversation logs, and orchestration activity.
4. **Project Mesh/peer communication** for this application’s agent-to-agent or machine-to-machine workflows.
5. **A repository-scoped Self Update specialist** intended to modify and validate Brain Studio itself under restricted tools.
6. **Database-backed provider/key failover controls** integrated with Brain Studio’s own logs and administration UI.

Hermes has extensibility (skills, MCP, and plugins), so some of these workflows could be recreated there; the difference is that Brain Studio already has its own focused implementation.

## Groq API support

### Brain Studio: yes, the code has a direct Groq inference route

`backend/agent/brain_langchain/api_manager/db_updater.py` seeds a `groq` provider at:

```text
https://api.groq.com/openai/v1/chat/completions
```

It also seeds several Groq model IDs. `api_caller.py` sends an OpenAI-compatible Chat Completions request to the configured URL, uses Bearer authentication, formats tools, and parses returned tool calls. The Brain LangChain README documents the `LLM_API_KEY_GROQ` environment-variable convention.

So the answer is **yes at the code/configuration level**, including the tool-calling path when the selected Groq model supports tool use. The seeded model list is static, not a live Groq catalog; confirm the model ID is still available to your account. I found no Groq-specific inference test in Brain Studio, and I did not make a live API request or inspect local secrets, so runtime success with your key/account is not verified.

### Hermes: yes, with a different integration shape

Hermes supports custom OpenAI-compatible endpoints, and its custom-provider code has Groq-specific handling for reasoning parameters. The local plugin catalog also contains an **optional community Groq provider plugin**; the inspected checkout does not have a bundled `plugins/model-providers/groq` directory. Hermes additionally has a built-in Groq Whisper transcription path, which is separate from LLM inference.

### Practical comparison

Both agents can use Groq for inference. **Brain Studio has Groq pre-seeded directly in its provider database**; Hermes has broader provider infrastructure and an optional community first-class provider plugin, as well as Groq speech-to-text. Neither conclusion proves that a particular API key, account limit, or model is currently working.

## Common ground

Both projects support model-backed tool use, specialist/subagent-style delegation, local command execution, web/browser-related work, and persistent conversation or run history. The meaningful difference is not “one has agents and the other does not”; it is **platform breadth and maturity versus focused integration with your own workstation and Google workflows**.

## Review scope and evidence notes

- The tagged `folw.html` is a **static simulation**: it uses a hard-coded demo plan, timers, and sample results. It is useful as a workflow illustration but is not evidence that the depicted run called a live API. The comparison therefore relies primarily on Python/React implementation and project documentation.
- Brain Studio’s worktree contains many modified and untracked files. This report describes the current inspected worktree, not a clean release or a claim that every feature has been exercised end to end.
- Hermes’ local checkout is at `8fc0374447`; its worktree also has local edits in `hermes_cli/plugins_cmd.py` and one related test. I did not inspect Hermes runtime secrets, its databases, or credential files.
- No complete test suite or live provider call was run for this documentation review.

### Main Brain Studio sources

- `README.md`
- `backend/agent/ARCHITECTURE.md`
- `backend/agent/orchestrator.py`
- `backend/agent/planner.py`
- `backend/agent/scheduler.py`
- `backend/agent/taskgraph.py`
- `backend/agent/embeddings.py`
- `backend/agent/single_agent.py`
- `backend/agent/tool_gateway.py`
- `backend/agent/permissions.py`
- `backend/agent/agent_profiles.py`
- `backend/api/routes/chat.py`
- `backend/api/routes/agents.py`
- `backend/api/routes/tools.py`
- `backend/agent/brain_langchain/api_manager/api_caller.py`
- `backend/agent/brain_langchain/api_manager/db_updater.py`
- `backend/tools/google_workspace.py`
- `backend/tools/machine_terminal.py`
- `backend/tools/peer_tools.py`
- `frontend/src/app/App.tsx`
- `folw.html`

### Main Hermes sources inspected

- `C:\Users\dell\AppData\Local\hermes\hermes-agent\README.md`
- `C:\Users\dell\AppData\Local\hermes\hermes-agent\providers\README.md`
- `C:\Users\dell\AppData\Local\hermes\hermes-agent\agent\context_engine.py`
- `C:\Users\dell\AppData\Local\hermes\hermes-agent\agent\context_compressor.py`
- `C:\Users\dell\AppData\Local\hermes\hermes-agent\agent\memory_provider.py`
- `C:\Users\dell\AppData\Local\hermes\hermes-agent\tools\delegate_tool.py`
- `C:\Users\dell\AppData\Local\hermes\hermes-agent\plugins\model-providers\custom\__init__.py`
- `C:\Users\dell\AppData\Local\hermes\hermes-agent\plugin-catalog\groq-provider.yaml`
- `C:\Users\dell\AppData\Local\hermes\hermes-agent\tools\transcription_cloud.py`
