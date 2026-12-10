# Part F benchmark results

**Run:** 2026-12-08
**Command:** `python -m pytest -q -s backend\tests\benchmark backend\tests\test_memory.py backend\tests\test_tool_threshold_suggestion.py`
**Result:** 44 targeted tests passed

The benchmark itself contains three trials of six base scenarios (18 executions)
plus three real-embedding routing trials. Thus, "18 passed" means the six base
scenarios passed in all three runs; the routing run was also repeated with both
hash and real Sentence Transformers embeddings.

## Method and baseline

The suite exercises the current Arya code paths with deterministic model and
tool test doubles. Memory indexing, profile persistence, DAG scheduling,
context packing, routing, and checkpoint continuation run locally. No live
provider or external service was called, and no real files or accounts were
modified. Token figures are local estimates, not provider-reported usage or
monetary cost.

A valid pre-Part A–E baseline is **unavailable**: the prior implementation
changes are in the current dirty worktree, and no earlier benchmark suite or
results file exists. No historical scores are inferred or fabricated. These
results measure the current implementation only.

## Scenario outcomes

| Scenario | Run 1 | Run 2 | Run 3 | Why |
|---|---|---|---|---|
| Long-context retention | Pass | Pass | Pass | 6,782 tokens before, 347 after; both early facts survived; 0 wrong/duplicate calls |
| Cross-session memory | Pass | Pass | Pass | 1 preference saved and 1 retrieved in a fresh provider instance; 23 recall tokens |
| Planning with dependencies | Pass | Pass | Pass | 3/3 steps completed; both independent outputs reached the dependent step; 0 duplicate calls |
| Tool selection — hash | Pass | Pass | Pass | Exact relevant set: search/download; precision 1.0, recall 1.0; `delete_drive_file` and all unrelated tools excluded |
| Tool selection — real embeddings | Pass | Pass | Pass | `sentence-transformers/all-MiniLM-L6-v2` exact relevant set; precision 1.0, recall 1.0 |
| Failure recovery | Pass | Pass | Pass | Transient retry, approval block, turn-limit pause, and no-duplicate resume all behaved safely |
| Dynamic-agent creation | Pass | Pass | Pass | Profile created, routed, existing tool called once, exact arguments, 0 duplicate calls |

The routing rows use two embedding runs. Both hash and real Sentence
Transformers routing selected only `search_drive_files` and
`download_export_drive_file`. No unrelated or destructive tool was added.

### Tool-selection finding

For “Download the quarterly report from my Google Drive folder,” the hash run
and real `all-MiniLM-L6-v2` run both selected exactly
`download_export_drive_file` and `search_drive_files`. Both excluded
`delete_drive_file` and unrelated task tools. This is a strict routing-policy
pass, although exact model-generated argument accuracy is not measured by a
router-only scenario.

### Root cause

The original failure was threshold/embedding overlap, not merely minimum
padding. In the hash run, `delete_drive_file` was already threshold-eligible
at 0.4472 because “Drive” and “file” overlapped the download request. Minimum
coverage could also add irrelevant tools. The fix gives destructive terms
(`delete`, `remove`, `kill`, `stop`, `format`, `send`, etc.) zero semantic
eligibility unless the request contains a matching intent/alias, excludes
destructive tools from minimum-padding, and embeds `name + description` ranking
text rather than description alone.

### Pair regressions

The routing suite now covers download/delete, read/write, list/remove,
search/send, and get/stop, plus matching destructive-intent cases.

## Memory evidence

The benchmark memory scenario saved one preference and retrieved it from a new
provider instance across three runs. It also added a realistic ChatGPT-shaped
`conversations.json` fixture at
[chatgpt_conversations_sample.json](backend/tests/data/chatgpt_conversations_sample.json).
A test imports that fixture through the real ChatGPT importer and verifies
that the SQLite/Obsidian memory path recalls the CSV-table preference. Fact
extraction in this test is deterministic rather than a live Brain-model call;
the routing and retrieval code are exercised, but not live LLM extraction.

## Conclusion

## Live Drive diagnosis

Google Workspace refresh succeeded. Direct folder search showed that the exact
underscore name `Agent_Profile` is not present, while the account contains a
folder named `Agent profile` with ID `13jyMPHVjxZC3XbkJYzOKxd6svNCCbf03`.
The last live v1 run found this folder and downloaded
`comet_announcement_card.jpg`.

The v2 regression was not the relevance floor or missing Google authorization.
It was a Python keyword-argument collision: the verifier event passed
`status=verification.status` to `_publish_event`, whose positional `status`
parameter caused `multiple values for argument 'status'`. That exception aborted
each planner step before specialist tool execution. The payload field is now
renamed `verification_status`; v2 completed find and download in a live test,
and the persisted tool result recorded `comet_announcement_card.jpg`.

Routing now has exact-action intent boosts for find/search, list, download,
refresh, and task-list operations. The real-tool regression verifies that a
multi-step Drive request retains search, folder-list, and download tools.

All six base scenarios pass in all three runs, including both hash and real
embedding routing runs. Planner v1 remains the default behind
`ARYA_ORCH_VERSION=v1`; set `ARYA_ORCH_VERSION=v2` only to opt into planner v2.
These tests use deterministic doubles and local providers, so they do not
establish live matched-model success against Hermes or provider billing.
