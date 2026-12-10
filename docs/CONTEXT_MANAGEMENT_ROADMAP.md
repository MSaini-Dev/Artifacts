# Context Management Roadmap: Arya vs. Hermes

**Reviewed:** 2026-12-04  
**Scope:** Current Arya/Brain Studio worktree compared with the locally available Hermes checkout. This is a source-based architecture review, not a live performance benchmark.

**Implementation update:** The current worktree now has a shared `ContextManager` used by the coordinator, specialists, standalone agent, planner, and verifier. It estimates request tokens, uses provider prompt-token usage when available, and compacts at 75% toward 40% of the context budget. The context-window limit can come from configured active models or `ARYA_CONTEXT_WINDOW_TOKENS`; without either, it uses a 32,768-token fallback. Archived source remains available in memory for the active run; durable checkpoints and cross-session retrieval are still future work.

## What actually goes to the model API?

**Correction:** Hermes does send conversation history. It builds a request copy from its session messages and may compact/prune that copy before sending it. The difference is not “Arya sends history, Hermes sends none”; the difference is how much history and tool output each request retains.

The JSON below shows a representative **tool-using model request after a tool has returned a result**. It is valid OpenAI Chat Completions-style JSON with illustrative placeholder content, not a captured live request or a promise that every provider receives identical fields. Arya’s sample is the specialist request; Hermes’ sample is its primary-agent request. Provider adapters can add, remove, or rename fields.

<table>
<thead>
<tr>
<th>Arya / Brain Studio — specialist request</th>
<th>Hermes — primary-agent request</th>
</tr>
</thead>
<tbody>
<tr>
<td valign="top">
<pre><code class="language-json">{
  "model": "configured-model",
  "messages": [
    {
      "role": "system",
      "content": "SPECIALIST_SYSTEM_PROMPT"
    },
    {
      "role": "user",
      "content": "SELF_CONTAINED_DELEGATED_REQUEST"
    },
    {
      "role": "assistant",
      "content": null,
      "tool_calls": [
        {
          "id": "call_arya_001",
          "type": "function",
          "function": {
            "name": "search_drive_files",
            "arguments": "{\"query\":\"Agent Profile\"}"
          }
        }
      ]
    },
    {
      "role": "tool",
      "tool_call_id": "call_arya_001",
      "name": "search_drive_files",
      "content": "{\"files\":[{\"id\":\"file_123\",\"name\":\"Agent Profile\"}]}"
    }
  ],
  "temperature": 0.15,
  "max_tokens": 8192,
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "search_drive_files",
        "description": "Search for files in Google Drive",
        "parameters": {
          "type": "object",
          "properties": {
            "query": {
              "type": "string"
            }
          },
          "required": ["query"]
        }
      }
    },
    {
      "type": "function",
      "function": {
        "name": "download_drive_file",
        "description": "Download a Google Drive file",
        "parameters": {
          "type": "object",
          "properties": {
            "file_id": {
              "type": "string"
            },
            "destination": {
              "type": "string"
            }
          },
          "required": ["file_id", "destination"]
        }
      }
    }
  ],
  "tool_choice": "auto"
}</code></pre>
</td>
<td valign="top">
<pre><code class="language-json">{
  "model": "configured-model",
  "messages": [
    {
      "role": "system",
      "content": "HERMES_SYSTEM_PROMPT_AND_ACTIVE_INSTRUCTIONS"
    },
    {
      "role": "user",
      "content": "EARLIER_USER_TURN"
    },
    {
      "role": "assistant",
      "content": "EARLIER_ASSISTANT_REPLY"
    },
    {
      "role": "user",
      "content": "CURRENT_TASK_AND_ANY_RECALLED_CONTEXT"
    },
    {
      "role": "assistant",
      "content": null,
      "tool_calls": [
        {
          "id": "call_hermes_001",
          "type": "function",
          "function": {
            "name": "read_file",
            "arguments": "{\"path\":\"C:\\\\work\\\\report.txt\"}"
          }
        }
      ]
    },
    {
      "role": "tool",
      "tool_call_id": "call_hermes_001",
      "name": "read_file",
      "content": "FILE_CONTENT_OR_TOOL_RESULT"
    }
  ],
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "read_file",
        "description": "Read a file",
        "parameters": {
          "type": "object",
          "properties": {
            "path": {
              "type": "string"
            }
          },
          "required": ["path"]
        }
      }
    },
    {
      "type": "function",
      "function": {
        "name": "search_files",
        "description": "Search files for matching text",
        "parameters": {
          "type": "object",
          "properties": {
            "query": {
              "type": "string"
            }
          },
          "required": ["query"]
        }
      }
    }
  ]
}</code></pre>
</td>
</tr>
</tbody>
</table>

### How to read the payloads

- **`messages` is the conversation sent in order.** An assistant tool call is an `assistant` message containing `tool_calls`; its output comes back as a separate `tool` message with the matching `tool_call_id`.
- **`tools` is outside `messages`.** It contains the function schemas the model is allowed to call on that request. The function call itself and its result are still recorded inside `messages`.
- The Arya example shows the **specialist** call. Arya has two layers: the coordinator first receives the chat history and a single `call_agent` tool schema; it then creates a specialist request. The specialist receives its own system prompt, the delegated request, and the tools selected from that profile. It does **not** automatically inherit the full chat history.
- The Hermes example shows a **primary-agent** call. Its request messages can include previous session turns, tool calls, and tool results. The context engine can compact/prune old material in the request copy while preserving relevant recent context; tool schemas are still a separate top-level field.
- Only two example tool schemas are shown for readability. Arya currently selects up to 15 ranked extra tools by default, plus any pinned tools. That is a ranking limit, not evidence that the first 15 are accurate. Hermes' actual schemas depend on configured toolsets; if progressive tool search is enabled, eligible MCP/plugin tools may be represented through a search/describe/call bridge instead.
- Arya’s tool-ranking data should be treated as preliminary until the specialist prompts and tool descriptions are finalized and routing results are measured. Keep the current ranking observable first; if later testing supports exposing five full schemas, tools whose full schemas are withheld need a discovery path (for example, search/describe) rather than names alone if the model must call them.

### Arya's outer coordinator request

The table's Arya JSON is the **specialist** request. Before it, the v1 coordinator makes a separate request: it receives the conversation history and has only `call_agent` as its exposed tool. This is a representative shape of that first coordinator request:

```json
{
  "model": "configured-model",
  "messages": [
    {
      "role": "system",
      "content": "ARYA_COORDINATOR_PROMPT_AND_SELECTED_SPECIALIST_DESCRIPTIONS"
    },
    {
      "role": "user",
      "content": "EARLIER_USER_TURN"
    },
    {
      "role": "assistant",
      "content": "EARLIER_ASSISTANT_FINAL_ANSWER"
    },
    {
      "role": "user",
      "content": "CURRENT_USER_REQUEST"
    }
  ],
  "temperature": 0.2,
  "max_tokens": 8192,
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "call_agent",
        "description": "Run a task through a registered specialist",
        "parameters": {
          "type": "object",
          "properties": {
            "agent_name": {
              "type": "string"
            },
            "request": {
              "type": "string"
            }
          },
          "required": ["agent_name", "request"]
        }
      }
    }
  ],
  "tool_choice": "auto"
}
```

The coordinator's tool call is returned by the model, then Arya starts the specialist request shown in the left column. That specialist request contains the delegated task and assigned operational-tool schemas, but not the coordinator's entire chat history. So Arya sends history to its **coordinator**; it does not automatically copy that history into each **specialist** context.

## Executive summary

Context management is **not just summarization**. It is the full process of deciding what information enters each model request, keeping the request within a model's token budget, preserving useful state as history grows, and safely recovering when compression or a tool call fails.

Hermes is ahead because its default context path combines token-usage tracking, context-pressure checks, tool-result pruning, protected recent history, and structured compression. Tool exposure is a separate but related factor: tool schemas consume context, while oversized or repetitive tool results can consume even more. Hermes has configurable toolsets and an optional progressive-disclosure tool-search path; this does **not** mean it always sends fewer tools. When tool search is enabled, it can defer eligible MCP/plugin schemas while keeping core tools exposed. Context length informs the budget for the tool-catalog listing; the current activation check is not simply “activate only after a context threshold is crossed.”

Arya already has useful foundations—specialist tool allowlists, pinned tools, a tool-output character cap, a single-agent history summarizer, and an opt-in v2 planner—but these pieces are not yet a unified, token-budgeted context system. The highest-priority change is to put one context builder/manager in **every** model-call path, especially the default v1 coordinator and specialist loop. Then make tool selection adaptive and semantically reliable, and evaluate both with repeatable long-context tests.

The existing comparison report rates current context-window management at **5.0/10 for Arya and 9.5/10 for Hermes**. Those are code-inspection judgments, not measured task-success rates.

## What “context management” includes

Treat these as separate budgets and behaviors:

1. **Conversation history:** Earlier user and assistant messages needed to understand the current request.
2. **Task state:** The goal, constraints, decisions, completed actions, unresolved steps, artifacts, and blockers.
3. **Tool schemas:** Instructions and parameter definitions sent to the model for available tools.
4. **Tool results:** Search results, file contents, logs, API responses, and other outputs appended after calls.
5. **Long-term memory:** Relevant facts recalled from previous conversations or saved user/project knowledge.
6. **Reasoning and output reserve:** Tokens needed for the model to reason and produce its next response.

Summarization mainly addresses old conversation history. It does not, by itself, solve large tool outputs, excessive tool schemas, missing task checkpoints, irrelevant long-term memories, or token-budget estimation.

## Current Arya state

### Context and history

| Path | Observed behavior | Practical consequence |
|---|---|---|
| Default assistant orchestration (`ARYA_ORCH_VERSION=v1`) | `chat.py` loads prior interactions into `history`; the v1 coordinator converts and passes that history to its model calls. No token-budget compaction is applied in that route. | A long conversation can keep growing in every coordinator request, regardless of which old turns matter. |
| V1 specialist loop | `_run_specialist` starts with its system prompt and the self-contained request created by `call_agent`, then appends model and tool messages for up to 16 turns. It does not call the single-agent `_trim_context` helper. | A long specialist task can grow without trimming. The specialist does not automatically receive the original conversation; important facts must be carried in the delegated request. |
| Standalone `single_agent` loop | `_trim_context` keeps the first user message and the last six grouped turns, and asks the configured model to summarize older turns in 3–5 sentences. The trigger is turn count, not measured token pressure. | It is a useful first step, but a few very large tool results can exceed the context window before six turns accumulate. A fixed-size summary may also discard exact details needed later. |
| Summary failure in `single_agent` | If the summary call fails, `_summarize_turns` returns an empty string. `_trim_context` still drops the middle turns and keeps the recent tail. | This can lose history precisely when the summarizer is unavailable. The safe policy should retain the original messages or use a deterministic fallback; never discard source context on a failed summary. |
| Tool-result size | The central tool gateway truncates each output to 12,000 characters. The specialist loop also stores results capped at 12,000 characters. | This limits a single result but is not a request-wide token budget. Many large results can still accumulate; character counts also vary in token cost. |
| Planner v2 | V2 adds DAG planning, concurrency, retries/replanning, acceptance checks, and per-run state, but it is opt-in. | Better planning does not itself compact the conversation or bound every model request. |

### Tool selection and tool context

- Arya first scores specialist descriptions and routes those meeting a default similarity threshold of `0.30`. If none pass, v1 falls back to **all** specialist candidates.
- The default embedder is a deterministic hashed bag-of-words. A provider embedding backend can be configured, but the default is `hash`; provider failures fall back to hashing.
- A specialist's assigned tools form the allowed candidate set. Pinned tools are always included, then the router adds up to **15** top-ranked extras by default. Pinned tools can make the final set larger than 15.
- Tool ranking has no minimum similarity cutoff: it chooses the top results even when all candidates are poor matches. A broad profile can therefore expose irrelevant schemas.
- Profile scoping is still valuable: a specialist cannot be routed tools outside its assigned allowlist. It should remain the hard permission boundary, even as relevance ranking improves.

**Conclusion:** Arya is not currently proven to pass fewer or more relevant tools than Hermes in every run. Its current selection is a fixed top-K over an allowlist, with a weak default similarity representation and no relevance floor. Hermes uses toolsets for explicit scope and can progressively defer eligible MCP/plugin schemas when tool search is enabled. That is schema-budget management, not evidence that Hermes always makes better tool choices.

## Why Hermes is ahead

Inspection of the local Hermes code shows a context-engine lifecycle that tracks model usage and provides hooks for preflight checks, compression, tool-result-only pruning, and request-specific context selection. Its default compressor adds several important behaviors:

- It has model-aware context thresholds and token tracking rather than relying only on a fixed number of turns.
- It prunes or summarizes old tool-result bodies before spending an LLM call on full conversation compression. Duplicate results can be replaced with references.
- It preserves tool-call arguments and protects a pending tool round so the model does not lose the result it is currently waiting to read or accidentally repeat a side effect.
- It selects a recent tail using a token budget, while preserving important head and recent-turn anchors.
- It creates structured summaries and validates them; incomplete summary responses are treated as failures rather than accepted as complete memory.
- It has fallback/cooldown behavior around compression failures. The source transcript is not supposed to be sacrificed merely because a summary attempt failed.
- Its separate memory-provider interface supports prefetching relevant context for a turn and syncing completed turns. Whether cross-session recall is active depends on memory configuration/provider.
- Its toolset system can scope which tools are enabled. When progressive tool search is enabled, it can replace eligible MCP/plugin schemas with search/describe/call bridge tools; core tools are not deferred by that mechanism. The catalog listing is budgeted using configuration and context length, but the inspected activation logic does not wait for a schema-share threshold before activating.

The key advantage is the **combination and placement** of these controls in the repeated request lifecycle—not simply that Hermes writes a summary. It works on both history and tool payloads, and it is designed around the model's actual context budget.

## Roadmap to exceed Hermes

“Better” should mean measurable improvements in retained facts, correct tool choice, safe recovery, and cost—not a larger summary or more configuration knobs.

### Phase 1 — Establish the baseline and prevent context loss

1. Add a shared context-management component used by:
   - v1 coordinator calls;
   - v1 specialist calls;
   - standalone `single_agent` calls;
   - v2 planner and verifier calls.
2. Before every provider request, estimate the **whole request**: system prompt, conversation/task state, tool schemas, tool results, memory, and reserved output. Prefer provider-reported usage to estimates when available; calibrate estimates by model/provider.
3. Log a compact context ledger per request: estimated/reported tokens by category, selected history, selected tools, pruned output count, compaction reason, and whether required task facts survived. Keep prompts and sensitive content out of ordinary logs.
4. Fix the summary-failure safety rule: if summarization fails or returns invalid/incomplete output, preserve the uncompressed source or use a deterministic extractive fallback. Do not silently drop the middle of the conversation.
5. Keep the existing 12,000-character output cap as a safety ceiling initially, but add a token-aware request budget because a character cap is not a context-window guarantee.

**Exit condition:** Every live LLM call path is measured and budgeted; summary failure cannot erase conversation state.

### Phase 2 — Build a reliable context packer and task checkpoint

Before each model call, construct a request-specific context pack in this order:

1. System/developer instructions and current user request (protected).
2. A compact, structured task checkpoint: objective, constraints, decisions, completed actions, verified outputs, outstanding work, blockers, and artifact identifiers.
3. Relevant retrieved facts from older turns or long-term memory, with source turn/session and confidence.
4. The most recent complete turns, selected by **token budget**, not a fixed turn count.
5. Only the tool results and schemas needed for the next step.
6. A reserved output/reasoning allowance.

Prune old tool payloads before summarizing. Preserve the exact tool-call arguments and call/result pairing, keep the current pending tool round intact, deduplicate identical outputs, and replace large old results with a short factual summary plus a reference to the stored full result. Keep the original transcript immutable so context can be rebuilt and audited.

Make the checkpoint factual and update it from tool outcomes, not only from model-written summaries. Preserve exact paths, IDs, numeric values, and completion/blocker status. This gives Arya more reliable continuation than a prose-only summary and helps avoid repeating completed side effects.

**Exit condition:** A long run can continue from a compact checkpoint while retaining exact identifiers and verified progress, and can reconstruct or inspect its original evidence.

### Phase 3 — Make tool exposure adaptive and relevant

1. Keep profile-assigned tools as the security/permission allowlist.
2. Replace default hash-only routing with configurable semantic embeddings plus lexical/capability metadata; make fallback mode visible in diagnostics rather than silently treating it as equivalent.
3. Replace fixed `top_k=15` as the sole policy with a **token-budgeted, relevance-gated** policy:
   - always retain required/pinned tools;
   - rank only within the profile allowlist;
   - stop adding tools below a validated relevance floor;
   - cap by estimated schema tokens as well as count;
   - allow a controlled second-stage search if the model demonstrates that the exposed set is insufficient.
4. Add progressive disclosure for large tool catalogs: expose a small search/describe/execute interface, then load full schemas only for the tools selected for the current task. Do not defer core safety/approval tools.
5. Improve tool descriptions and add capability metadata (read/write, service/domain, required inputs, side-effect risk, and typical output size). Use this metadata for both routing and context budgeting.
6. Make output shaping tool-aware: retain high-value fields, bound search results, and store full outputs separately when later inspection may be needed. Never summarize away an error, permission result, exact identifier, or evidence needed for the next action.

**Exit condition:** Relevant tasks get the necessary tools, irrelevant schemas are excluded, and selection quality improves without weakening profile permissions.

### Phase 4 — Add retrieval and robust long-term memory deliberately

Keep three layers distinct:

- **Working context:** current turn and active tool round.
- **Task/session memory:** checkpoint and evidence for the current run.
- **Long-term memory:** stable user/project facts retrieved only when relevant.

Use query-conditioned retrieval with provenance, recency, and confidence. Avoid injecting an entire memory store into every prompt. Provide a way to correct or forget stored facts, and measure false recall as well as missed recall.

**Exit condition:** Cross-session facts improve task performance without causing stale or unrelated memories to steer the agent.

### Phase 5 — Benchmark against Hermes

Run both agents with the same model, task, available capabilities, context window, and execution limits. Use multiple runs per case and explicit acceptance checks. Include:

1. **Long-context retention:** facts introduced early, mixed with distractors, required late.
2. **Large tool output:** many results, duplicate results, and one result containing a critical exact ID.
3. **Tool selection:** relevant tools plus many similar but irrelevant tools; include a task where the right tool is not lexically similar to the request.
4. **Failure-safe compaction:** summary provider unavailable, malformed summary, and context pressure during a pending tool call.
5. **Continuation:** interrupt at a blocker or turn cap; verify continuation uses completed-work state and does not repeat side effects.
6. **Cross-session memory:** one saved fact, a fresh session, and unrelated competing memories.

Track task completion, required-fact recall/precision, tool-selection precision/recall, unnecessary tool schemas and calls, duplicate side effects, context-overflow/failure rate, tokens/API cost, and latency. Do not claim Arya is better until it improves on Hermes across a predeclared suite without losing safety or correctness.

## Recommended implementation order

1. **Immediate:** shared token/context ledger and safe summary-failure behavior.
2. **Next:** one budget-aware context packer used by v1 coordinator and specialist loops, then bring single-agent and v2 onto the same contract.
3. **Then:** prune/deduplicate old tool outputs and persist structured task checkpoints.
4. **Then:** improve semantic routing and replace unconditional top-15 with relevance plus schema-token budgets.
5. **Finally:** progressive tool disclosure, long-term memory retrieval, and the matched benchmark suite.

This order targets the current failure mode first: Arya cannot manage context consistently if only one of its several model-call paths trims it. Better routing will reduce unnecessary schemas and calls, but it cannot substitute for correct history/task-state management.

## Evidence and limits

- Arya evidence: `backend/api/routes/chat.py`, `backend/agent/orchestrator.py`, `backend/agent/single_agent.py`, `backend/agent/routers.py`, `backend/agent/embeddings.py`, `backend/agent/tool_gateway.py`, `backend/agent/brain_langchain/langchain_wrapper.py`, and `backend/agent/brain_langchain/api_manager/api_caller.py`.
- Hermes evidence: `agent/context_engine.py`, `agent/context_compressor.py`, `agent/memory_provider.py`, `agent/turn_context.py`, `agent/transports/chat_completions.py`, `model_tools.py`, and `tools/tool_search.py` in the local Hermes checkout.
- Hermes memory recall and progressive tool search are configuration-dependent; neither should be described as necessarily active in every installation. In the inspected tool-search implementation, context length budgets the listing, but activation is not gated by crossing that budget threshold.
- The user’s evaluation rubric/results were not provided. This roadmap explains code-supported architectural differences, but cannot attribute a particular training/evaluation mark to one cause without the failing examples or metrics.
- The repository worktree already contains unrelated modifications. This document does not modify or revert them.
