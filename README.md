# Brain Studio

Brain Studio combines a FastAPI agent backend, a React/Vite interface, and a
peer-to-peer Mesh service.

## Project layout

```text
artifacts/
├── backend/
│   ├── server.py           # Legacy import facade
│   ├── run_server.py
│   ├── api/
│   │   ├── app.py          # FastAPI app, middleware, and static serving
│   │   ├── schemas.py      # Shared request models
│   │   ├── shared.py       # Shared API helpers and dependencies
│   │   └── routes/
│   │       ├── database.py
│   │       ├── tools.py
│   │       ├── agents.py
│   │       ├── conversations.py
│   │       ├── mesh.py
│   │       ├── chat.py
│   │       ├── playground.py
│   │       └── logs.py
│   ├── agent/
│   │   ├── brain_langchain/
│   │   ├── single_agent.py
│   │   └── multi_agent.py
│   ├── tools/
│   ├── tests/
│   ├── data/
│   └── static/          # Legacy UI assets
├── mesh/
│   ├── server.py
│   └── mesh/
├── frontend/            # React/Vite app
├── .env
├── setup.bat
└── start.bat
```

## Windows setup and launch

1. Install Python 3 and Node.js.
2. Run `setup.bat` once from this directory.
3. Configure provider keys and Mesh settings in the root `.env`.
4. Run `start.bat`.

The script opens separate terminals for the Mesh node, Brain API, and Vite UI.
Open the UI at `http://127.0.0.1:5173`.

Running `start.bat` again reuses the running Brain API and UI. When it starts
a service, it prints the path to its startup log and checks that the UI can
reach the API before reporting success.

## Mesh agent calls

Set the same private `MESH_AGENT_TOKEN` on each laptop in its root `.env`.
The Brain API binds to LAN interfaces when that token is configured. On a
trusted Windows LAN, run `allow_mesh_firewall.bat` as Administrator on each
laptop to permit Mesh traffic from the local subnet. Do not expose these ports
on public networks.

## Tool-RAG orchestration

The Brain stack includes Arya's agent-scoped tool-RAG flow under
`backend/agent/brain_langchain/orchestration/`. It uses the existing `brain()`
path for planning, specialist tool loops, and final response composition. See
the [orchestration README](backend/agent/brain_langchain/orchestration/README.md)
for configuration, approval requirements, the offline demo, and the test plan.

The built-in Chat profiles keep operational tools scoped to specialists: Arya
delegates through specialist profiles and has no direct operational tools.
Machine gets host-laptop terminal and filesystem tools, Self Update gets
repository-scoped Arya source-code and validation tools, Web Researcher gets web-search tools,
and Google Cloud gets Google service tools. Arya routes machine-level tasks to Machine and
changes to Arya's own codebase to Self Update. You can also select a specialist
directly from the Chat agent selector. Orchestrated shell and email actions
from Machine require approval; because the chat UI does not yet provide an
approval dialog, those actions are denied rather than run without confirmation.
Self Update's command runner is limited to repository tests, validation, and
read-only Git inspection.

### Adaptive routing

The agent router uses `ARYA_AGENT_SCORE_THRESHOLD` (default `0.30`) and
selects the two best candidates if none meet it. The specialist tool router uses
`ARYA_TOOL_SCORE_THRESHOLD` (default `0.20`) and
`ARYA_TOOL_MINIMUM` (default `3`), includes the minimum eligible tools when
available, and caps the total at 15. Profile allowlists constrain ordinary
tools; pinned tools are retained.

Routing defaults to local Sentence Transformers embeddings, with deterministic
hash embeddings as a fallback. Set `ARYA_EMBEDDING_BACKEND=hash` for fully
offline routing, or set `ARYA_EMBEDDING_MODEL` to choose another local model.
The first use may need to download the configured model.
The small starter label set can be evaluated with
`python -m backend.scripts.suggest_tool_threshold`; its suggested threshold is
for review only and should be checked against representative tasks before
changing runtime defaults.

### Recovery checkpoints and planner context

Chat specialist turns are checkpointed in the same SQLite database as
conversation logs. Continue prompts after a turn limit or a checkpointed failure
resume saved messages and completed tool results. Authentication failures stay
paused until the service is reconnected; their original errors remain in the
log. If a tool call has no recorded result, Arya pauses rather than replaying a
possibly completed side effect.
Planner v2 includes completed dependency outputs and blackboard facts in each
step request, then persists the blackboard and task graph at the end of the run.
V1 remains the default. Set `ARYA_ORCH_VERSION=v2` to opt into the planner
path; v2 is available for comparison but is not enabled until its recovery,
history, synthesis, and live verification checks pass.

### Part F benchmark

Run the deterministic, offline benchmark suite with
`python -m pytest -q -s backend\tests\benchmark`. It repeats six scenarios
three times using test doubles; it does not call a live model or external
services. Estimated token counts are not provider usage or billing data. See
[benchmark_results.md](benchmark_results.md) for acceptance results and known
gaps.

## Long-term memory

Arya's optional memory feature uses `ARYA_MEMORY_VAULT_PATH` (default
`data/AryaMemory_Primary`) and writes generated notes only under `AryaMemory/`.
Conversation exports are parsed in memory, deduplicated by content hash, and
are not copied into the vault. Secret-like and sensitive personal facts are
excluded; facts below `ARYA_MEMORY_CONFIDENCE_THRESHOLD` (default `0.78`) go to
the review queue. The SQLite FTS5/vector index is derived and can be rebuilt
from the Markdown notes.

Use `python -m backend.memory import <path>` to import ChatGPT, Claude, Markdown,
or text conversations; `python -m backend.memory reindex` to rebuild search;
`python -m backend.memory search "<query>"` to retrieve facts; and
`python -m backend.memory review` to list pending facts. Approve or reject a
review entry with `review --approve <id>` or `review --reject <id>`. The
optional stdio MCP server runs with `python -m backend.memory.mcp_server`.
To inspect live-LLM fact extraction quality on five sample conversations, run
`python -m backend.memory extract-check --limit 5`. It prints extracted facts
without writing them to the vault or review queue.
Install its isolated dependencies with
`python -m pip install -r backend/memory/requirements-mcp.txt`.

## Google Workspace tools

The tool registry exposes 31 purpose-specific Google tools for Drive, Gmail,
Sheets, and Tasks, including email search/read/send, Drive file operations,
spreadsheet reads/writes, and task/task-list management. Set
`GOOGLE_OAUTH_CLIENT_SECRETS` to the path of a Google OAuth desktop-client JSON
file before using them. Connect or reconnect from the project root with
`python -m backend.tools._google_workspace_auth`; set
`GOOGLE_WORKSPACE_TOKEN_PATH` to choose another token path. The app saves the
authorized token to `backend/tools/google_workspace_token.json`.
Google opens a consent page once and the app stores the refresh token locally.
Expired access tokens are refreshed automatically on later tool calls. Run the
consent command again only if Google revokes the grant or reports `invalid_grant`.
The OAuth grant includes Drive, Gmail, Sheets, and Tasks access so the tools can
perform the documented read/write operations. Keep the client-secret and token
JSON files private; they are ignored by Git.

## Voice replies in Chat

In Chat, hold the microphone button to record and release it to transcribe and
send the message. Space or Enter works while the microphone button is focused.
Switch **Reply in text** to **Reply in voice** to hear replies to both typed and
recorded messages. Chat keeps the full answer and its code blocks. A separate
prompt prepares a short plain-text script for the selected speech engine.

Install the optional engines in the backend Python environment with
`python -m pip install -r backend/requirements-voice.txt`. Piper uses the
installed ONNX voices and companion JSON files in `PIPER_VOICES_DIR`, which
defaults to `E:\Personal\TTS_Benchmark\models\piper`. Coqui uses PyTorch and
torchaudio and defaults to the English multi-speaker VCTK model. That model
requires eSpeak NG on PATH and is downloaded on first use. Set
`COQUI_TTS_MODEL` to use another installed or downloadable Coqui model.

## Voice Playground

The Playground has two recording flows. Hold the push-to-talk control to record;
releasing sends the clip to Gemini for transcription and places the recognized
text in an editable box. It does not send that text to Arya. Headset
Play/Pause buttons are controlled by the browser or operating system and do not
reliably expose press-and-release events to a web page, so use the visible
hold-to-record control. The separate manual recording flow still transcribes
the clip, gets a short, tool-free reply from the configured Brain model, and
generates speech with the Kokoro
`Multi_Voice.py` script when Kokoro and `soundfile` are installed in the backend
Python environment; otherwise, the browser's built-in speech voice reads the
reply. Short recordings are sent inline to Gemini without using its asynchronous
file-upload service. Transcription first uses `gemini-3.5-transcribe` and retries
with `gemini-3.8-flash` if the dedicated model returns no text. Set
`GEMINI_API_KEY` for transcription and install `google-genai` in the backend
environment. Set `PLAYGROUND_TRANSCRIPTION_FALLBACK_MODEL` to override the
fallback model. The script defaults to
`E:\Personal\Code\Project\Tech\TTS\kokoro\Multi_Voices\Multi_Voice.py`; set
`KOKORO_SCRIPT_PATH` to use another location. Set
`PLAYGROUND_TRANSCRIPTION_MODEL` to override `gemini-3.5-transcribe`.

## Development checks

```powershell
python -m pytest backend\tests
Set-Location frontend
npm run lint
npm run build
```


## Specialist tool calls

Tools return `{status_code, message, data}`. A 200 means success. A 207 carries
successful and failed items, so specialists preserve successful work and retry
only failed items when safe. Use a direct tool or a batch call when one call
suffices. Use `run_script` for dependent steps and loops over results. The
specialist receives the selected tool descriptions and, when `run_script` is
available, compact Python signatures. Scripts call `tool(name, **kwargs)`.

Scripts start with 120 seconds of active wall time and 50 tool calls. Set
`ARYA_SCRIPT_TIMEOUT_SECONDS` or `ARYA_SCRIPT_TOOL_CALL_CAP` on the backend
to change the limits. A script may request lower limits. Time spent processing
a tool call in the parent, including approval, is excluded from the script timer.
Scripts can use selected helpers from `json`, `re`, `math`, `datetime`,
`itertools`, and `collections`. Import statements remain blocked.
`run_script`, `create_tool`, `find_tools`, and `ask_agent` return 403 inside scripts.

Large output is saved under `data/script_outputs/` by default. Set
`ARYA_SCRIPT_OUTPUT_DIR` on the backend to choose the storage directory.
The tool returns the file path and a short preview.

Run the scripted Drive benchmark with
`python -m pytest backend/tests/benchmark/test_download_efficiency_harness.py -s`.
The harness counts fake model calls and estimates tokens from serialized text.


Parent tool calls have a 120-second timeout
(`ARYA_SCRIPT_PER_TOOL_TIMEOUT_SECONDS`). The overall script budget is 900
seconds (`ARYA_SCRIPT_OVERALL_TIMEOUT_SECONDS)) and includes tool execution.
Both budgets exclude approval waits. A tool timeout returns 408 to the script.
An already-running synchronous tool can continue in the parent after a 408.
Check its outcome before retrying a write.

Run the eight-case real Brain evaluation with
`python -m backend.tests.benchmark.real_script_eval`. It sends fixture prompts
to the configured provider and runs scripts against deterministic tools.
Use credentials already supplied through the process environment or existing
key store. The command skips in offline mode or when no configured provider
can be reached. Its table shows syntax errors, wrong names, retries, LLM calls,
and provider-reported token usage.

## Clean start and history recovery

From the repository root, set the paths explicitly for the clean local profile.
The process settings take precedence over any file-based configuration.

```powershell
$env:DB_PATH = Join-Path (Get-Location).Path 'backend/data/API_Store.db'
$env:ARYA_MEMORY_VAULT_PATH = Join-Path (Get-Location).Path 'data/AryaMemory_Primary'
.\start.bat
```

Open http://127.0.0.1:5173/ once the backend and UI have started. Open
`data/AryaMemory_Primary` as an Obsidian vault for normal use.
Use `data/AryaMemory_Test` for manual experiments in a separate process, with
`DB_PATH` set to a different database. Pytest automatically uses its own
temporary database, test vault, tool registry, undo directory and session token.
Live Google tests use a separate test OAuth token path.
The earlier vault at `E:\AI\Arya_Vault` is retained in place.

History archives are private local data under `data/history_archives/`. Each
successful archive has a manifest with row counts and a SHA-256 checksum.
The reset keeps schema and configuration. Stop Arya before running the archive
command again.

```powershell
python -m backend.scripts.archive_history backend/data/API_Store.db data/history_archives
```

To inspect an archive in Arya, stop the app, copy the archived database to a
new filename, then launch Arya with `DB_PATH` pointing to the copy. Use a
separate vault or the testing vault. Keep the original archive untouched.

```powershell
$archive = 'data/history_archives/20261209T120251.812325Z/API_Store.archive.db'
$restoreCopy = Join-Path (Get-Location).Path ('data/API_Store.restored-' + (Get-Date -Format 'yyyyMMdd-HHmmssfff') + '.db')
Copy-Item -LiteralPath $archive -Destination $restoreCopy -ErrorAction Stop
$env:DB_PATH = $restoreCopy
$env:ARYA_MEMORY_VAULT_PATH = Join-Path (Get-Location).Path 'data/AryaMemory_Test'
.\start.bat
```

Compare `Get-FileHash -Algorithm SHA256 -LiteralPath $archive` with the manifest
before restoring. Reapply the clean-start variables above to switch back.
