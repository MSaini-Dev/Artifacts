# Tools Audit & Redesign Plan (Phase 1)

**Total Registered Tools:** 104 across 24 modules (`backend/tools/tools_registry.json`)  
**Status:** Read-only audit. No existing tools have been deleted or renamed yet.

---

## 1. Proposed `FIXED_TOOLS` (Always Injected)
Every agent receives these 4 fixed tools regardless of router score:
1. `create_tool` — Create a new tool in `backend/tools/` (every call requires approval; newly created tools are **disabled** until user-approved).
2. `find_tools` — *(New)* Search only the calling agent's **profile-allowed** tools by keyword and dynamically unlock matching tools for the remainder of the current task (all calls still go through `execute_tool` and approvals).
3. `run_script` — Execute a constrained `python -I` subprocess with no inherited credentials; explicit `tool(name, ...)` calls use the caller profile and permission gateway.
4. `ask_agent` — Delegate a sub-question to a peer specialist agent.

*(Note: `restore_undo_snapshot` is NOT in `FIXED_TOOLS`; it is assigned to `machine` and `self_update` only, with approval required.)*

---

## 2. Google Drive & Google Tasks Audit (Priority)

### Current Google Drive Tools (13 tools across 3 modules)
- `backend.tools.drive_search`:
  - `list_drive_folders_by_name(names)` — Search Drive folders by name.
  - `list_drive_folder_items(folder_id)` — List non-trashed items in a single folder.
- `backend.tools.list_drive_root_items_tool`:
  - `list_drive_root_items()` — List root items.
- `backend.tools.google_workspace`:
  - `search_drive_files(query, page_size, page_token, operation, count)` — Raw Drive `q` query.
  - `read_drive_file(file_id, include_content, export_mime_type)` — Read metadata/content of 1 file.
  - `download_export_drive_file(file_id, destination_path, export_mime_type)` — Download/export 1 file at a time.
  - `upload_create_drive_file(...)`, `update_move_copy_drive_file(...)`, `delete_restore_drive_file(...)`, `manage_drive_comments(...)`, `manage_drive_permissions(...)`, `manage_drive_revisions(...)`, `manage_shared_drives_and_access(...)`.

### Diagnosis of Earlier Drive "Find Folder" Failure
1. **Plain-text `query` vs Drive `q` syntax (Confirmed):** Confirmed directly by running `search_drive_files('profile')` against the Drive API, which returned `HttpError 400: Invalid Value (location: 'q')`. `drive_find` will only treat `query` as Drive syntax if it matches a clear `field + operator + quoted value` pattern; otherwise it will treat it as plain text and escape single quotes and backslashes.
2. **Live test 404 (Confirmed):** `test_legacy_drive_folder_search_uses_shared_oauth_and_paginates` and `test_legacy_drive_folder_listing_uses_shared_oauth` in `backend/tests/test_google_workspace_tools.py` hit the live Google Drive API with a dummy ID (`"folder'one"`), causing `HttpError 404: File not found`. These will be mocked, with any real-API check behind a skip flag.

### Proposed Drive Merges (Batch-Capable)
1. **Implemented `drive_find(query="", folder_id="", page_size=1000)`**
   - Searches by file-name phrase, optionally limits the search to a Drive folder, and follows page tokens.
   - It does not recursively traverse folders; callers pass discovered file IDs to `drive_download`.
2. **Implemented `drive_download(file_ids, destination_dir, export_mime_type="application/pdf")`**
   - Calls `download_export_drive_file` for each provided file ID.
   - Enforces 100 files, a 500 MiB cumulative download cap, and `destination_dir` inside configured allowed roots.
   - Classified as `WRITE` in `permissions.py` with `dest_dir` as path and undo snapshot support.
   - Returns `200` (all ok) or `207` (partial success with `ok` and `failed` lists).
3. **Destructive tools kept separate:** `delete_drive_files` and `delete_tasks` require a gateway authorization context. A model-settable confirmation argument does not authorize them; the gateway classifies them as `DELETE` and asks in `auto_safe` mode.
4. **`machine_terminal_run`:** Do not merge process start/read/stop into `machine_terminal_run` for the stop action, and do not touch `execute_command`.

### Current Google Tasks Tools (6 tools in `backend.tools.google_workspace`)
- `manage_tasklists`, `create_tasklist`, `list_tasks`, `add_task`, `update_complete_task`, `delete_task`.
- **Proposed Merge:** `tasks_manage(operation="list_lists"|"create_list"|"list"|"add"|"update"|"complete"|"delete", tasklist_id=None, items=None, ...)` supporting batch `items=[...]` for adding/completing/deleting multiple tasks in one call (returning `207` on partial failure).

---

## 3. Other Tool Families & Overlaps
| Module | Current Count | Overlap / Issue | Proposed Merge |
|---|---:|---|---|
| `machine_files.py` + `file_ops.py` | 15 | Overlapping read/write/list/edit (`read_file` vs `machine_read_file`, etc.) | Keep `machine_*` as primary; add batch `machine_read_files(paths=[...])` |
| `machine_terminal.py` + `execute_command.py` | 5 | `machine_read_process_output`, `machine_start_background_process`, `machine_stop_process` all wrap the same `machine_terminal_run` | Consolidate into `machine_terminal_run` (keep aliases) |
| `browser_tools.py` | 8 | Clean, distinct | Keep as-is |
| `music_tools.py` | 12 | Clean, distinct | Keep as-is (`music_download` can accept `urls: list[str]` in Phase 4) |
| `self_update.py` | 6 | Repo-scoped, clean | Keep as-is |
| `dense_web_search.py` | 4 | `clean_html`, `search_duckduckgo_api`, `search_duckduckgo_html` are internal helpers exposed as tools | Mark helpers internal / disable in registry |
| Webcam/Face (`capture_admin_image`, `detect_*`, `face_id_*`, `read_id_strap`) | 6 | Single-purpose scripts | Keep disabled or low-priority unless requested |

---

## 4. Suggested Prompt Adjustments
1. **Universal Envelope & `ToolResult`:** Keep `ToolResult` as the internal dataclass in `tool_gateway.py` (so existing callers/tests don't break) and add `.envelope` (`{"status_code": int, "message": str, "data": Any}`) which is serialized to the LLM.
2. **`207` Partial Success:** Keep `207` with `data: {"ok": [...], "failed": [...]}` as specified — it is clear and lets the agent retry only failed items.
3. **`find_tools(query)`:** When called, it should both return matching tool specs AND add those tool names to the current specialist loop's active allowed tools for the rest of the task.

## 5. Phase 5 `run_script` implementation

- Executes with `python -I`, an empty temporary working directory, and an environment allowlist containing only OS runtime variables. API keys, tokens, and credential variables are not copied.
- Imports, filesystem/network/process modules, environment names, introspection helpers, dunder attribute access, and class definitions are rejected by AST validation. The script receives a small builtins allowlist.
- `tool(name, **args)` communicates over private temporary request/response files. Each explicit call is resolved against the caller profile and sent through `execute_tool`; outputs are returned as data. Out-of-profile calls return 403 and are audited as denied.
- Defaults are 120 seconds of active wall time, 50 tool calls, and 24,000 source bytes. Parent tool execution and approval waits pause the timer. Output above the inline cap is saved to a file and returned as a path with a preview. Windows timeout handling uses `taskkill /T /F` to terminate the process tree.
- Tests cover forbidden imports and introspection, environment isolation, timeouts, output and call caps, 403 results, and per-call audit records.


## 6. Prompt and benchmark changes

Built-in specialist prompts use a short role description and a shared envelope
contract. A 207 keeps the task partial until failed items are resolved.
Coordinator prompts keep related steps together where a specialist can compose
them with `run_script`. Single actions and supported batches use direct calls.

When the script tool is selected, signatures and one-line docstrings accompany
the normal tool descriptions. Scripts have selected helpers from six standard
library modules. The four fixed tools are excluded from script execution and
return an audited 403 if requested.

The fake model benchmark runs a scripted folder lookup, child listing, and batch
download through the script runner with fixture responses. Call counts are
observed in the harness. Token counts are estimates, and live Google and LLM
measurements are tracked separately.
