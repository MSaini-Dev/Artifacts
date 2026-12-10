# Context Management Implementation Plan

## Goal

Keep every model request within its context budget while preserving the task facts needed to finish correctly. Trigger compaction from context pressure, not a fixed number of interactions.

## Current implementation status

The shared manager is now wired into the coordinator, specialists, standalone agent, planner, and verifier. It uses provider usage when available, otherwise estimates tokens, and compacts at 75% toward 40% of the configured context window. Full removed context is retained in the manager's in-run archive; durable checkpointing is still a follow-up.

## Approach

1. **Measure each request:** Estimate tokens for prompts, history, tool schemas, and tool results before every model call. Reserve space for the model response.
2. **Use one context manager everywhere:** Apply the same budget-and-compaction flow to the coordinator, specialist loop, standalone agent, and planner. Specialists should retain a concise task checkpoint plus recent relevant turns.
3. **Compact safely when needed:** Summarize older turns and oversized, completed tool results; preserve recent tool-call/result pairs, exact IDs and paths, decisions, completed work, and blockers. Keep original history available. If summarization fails, do not discard the source context.
4. **Route tools adaptively:** Replace unconditional top-15 extras with relevance-gated selection under a schema-token budget. Keep pinned tools and profile allowlists as hard constraints; log scores and selected tools so routing quality can be measured.
5. **Validate with focused tests:** Cover context pressure, large tool outputs, summary failure, tool-call pairing, and tasks requiring early facts. Track retained-fact accuracy, tool-selection quality, token use, and completion.

## Important routing note

Top-p usually controls model token sampling; it is not a drop-in replacement for the router's top-k tool ranking. The current router ranks tools by cosine similarity, so first use an adaptive relevance threshold and token budget. Consider cumulative-probability selection only if the routing scores are calibrated into meaningful probabilities.

## Implementation order

Shared token-aware context manager → integrate into every model-call path → add adaptive tool selection and routing metrics → run regression benchmarks and tune thresholds.

For the broader current-state analysis and benchmark design, see [CONTEXT_MANAGEMENT_ROADMAP.md](./CONTEXT_MANAGEMENT_ROADMAP.md).
