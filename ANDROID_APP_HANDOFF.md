# Android App Handoff

## Objective

Create an Android client for Brain Studio that can be used while the Brain
backend remains running on the user's Windows PC.

The user workflow should be:

1. Start Brain Studio on the PC.
2. Start a secure tunnel from the PC to the running app.
3. Copy the tunnel's HTTPS URL.
4. Open the Android app's **Settings**, paste the URL, save it, and connect.
5. Use the existing Brain Studio interface and backend from Android.

The app must not require the backend or database to run on Android. The PC
remains the source of truth for conversations, profiles, tools, settings, and
provider configuration. Do not hard-code a URL, provider key, token, or
tunnel-provider credentials into the Android app.

## Important existing architecture

- Backend: FastAPI, launched with `python -m backend.run_server`; default port
  is `8000`.
- Frontend: React + TypeScript + Vite in `frontend/`; `start.bat` launches
  Vite on port `5173`.
- The existing Vite server proxies `/api` and `/openapi.json` to
  `http://127.0.0.1:8000` and proxies `/ws` as a WebSocket to the backend.
  See `frontend/vite.config.ts`.
- Vite is a development server, not a production hosting strategy. A tunnel
  host may be rejected by Vite's host validation; if using this dev path,
  allowlist only the exact generated tunnel hostname. Do not disable host
  validation globally.
- Frontend API calls are relative paths (`/api/...`). Live chat and flow
  updates use same-host WebSockets (`/ws/...`).
- The FastAPI root serves `backend/static/index.html` only if that file exists.
  Vite's normal build output is `frontend/dist`; it is not automatically
  installed into the backend static directory. The current dev launcher keeps
  the UI and API on separate ports.

### Single-origin tunnel requirement

The Android client needs one base URL where the UI and its API are both
reachable. For the existing dev setup, tunnel to the Vite UI on port `5173`;
Vite forwards `/api`, `/openapi.json`, and `/ws` to port `8000`. Configure the
tunnel/reverse proxy to support WebSocket upgrades and keep these paths on the
same host.

Do **not** tunnel only to backend port `8000` and expect the current React UI to
appear there. If using a production Android-native UI instead of a WebView,
the tunnel can target the API as long as it forwards all required HTTP and
WebSocket routes. A production web UI deployment needs an explicit static
asset-serving/reverse-proxy setup.

Prefer a WebView that loads the configured base URL if the goal is to show the
same complete frontend. This preserves current responsive layout, page
behavior, markdown, and existing feature work. If building native Android
screens, use the page and API inventory below as the parity contract.

## Android-specific requirements

### Backend URL settings screen

The Android app must add its own settings screen; the current web frontend
does not have an app-server URL setting. Do not confuse this with the existing
backend agent-permissions endpoint `/api/settings/agent`.

The screen should provide:

- A text field for the full tunnel origin, e.g. `https://random-name.example`.
- Save and **Test connection** actions.
- Clear connection states: unconfigured, testing, connected, and error.
- A useful error for invalid scheme, unreachable host, server error, or
  authentication failure.
- A way to edit/clear the saved URL.
- URL normalization: trim whitespace and trailing `/`; accept only `https://`
  by default. Allow `http://` only for an explicitly enabled local/LAN
  development connection.
- Persist the URL on-device (Android DataStore preferred). Do not clear it
  after app restarts.
- Test the URL with `GET {baseUrl}/api/stats`; this endpoint returns JSON and
  is a simple API health check. Optionally also verify `GET /openapi.json`.
- Every HTTP call must use the saved base URL. WebSocket connections must use
  `wss://` for an `https://` origin and `ws://` for an `http://` origin.
- When using a WebView, load `{baseUrl}/` and keep app navigation and API
  requests on the configured host.

The tunnel is created by the user or a separate PC-side tunnel tool; this
project currently has no API that creates tunnels or issues random URLs. Do not
silently assume a specific tunnel provider. The Android app should accept a
URL the user has already generated.

### Security and connectivity

- Use TLS (`https`/`wss`) for tunnel connections. A public tunnel exposes a
  powerful PC agent; recommend a tunnel with access control and only share its
  URL with trusted users.
- Never store or transmit LLM provider API keys from Android. Those remain in
  the PC backend environment/database references.
- The backend middleware checks `X-Mesh-Agent-Token` for non-loopback HTTP
  requests and WebSockets. Whether a tunnel connection is seen as loopback or
  remote depends on the tunnel/proxy. Test this exact deployment path; do not
  bypass the check by forwarding untrusted headers.
- `ARYA_TOKEN_AUTH` can make `X-Arya-Token` mandatory for `/api/chat`,
  `/api/approvals`, `/api/settings`, and `/api/undo`. Its default is optional.
  `/api/auth/token` reports the session token and whether strict auth is
  enabled; do not expose this endpoint publicly without trusted tunnel access
  controls. The current React `apiRequest` helper does not attach either token
  header by default.
- For a native client that must supply a token, use an explicit secure
  credential flow and Android secure storage. Do not put tokens in the URL or
  source code.
- Native HTTP clients do not enforce browser CORS, but WebViews do. The backend
  CORS allowlist currently defaults to localhost development origins; configure
  `ALLOWED_ORIGINS` if a separate browser origin is used. A same-origin WebView
  setup avoids most CORS configuration.
- Show actionable network errors and offer retry; do not report the backend as
  connected merely because the URL was saved.

## Existing UI pages

The web app is one responsive workspace shell with a sidebar, page header,
backend-health indicator, refresh action, and dark/light theme toggle. Existing
web navigation uses URL fragments; these are page identifiers, not backend
routes.

| Page / fragment | Purpose and key behaviors |
|---|---|
| Chat `#chat` | Conversation history/search, create/rename/delete conversations, agent or direct-model mode, agent selection, temperature and turn limit, text/code file attachment (up to 1 MB), voice dictation, markdown responses, executed-tool details, live progress, and pending approval cards with approve-once/reject controls. |
| Master mode `#master` | Alternate chat view with a live orchestration canvas, run status, prompt, event stream, playback/step controls, and selection of past messages to replay their flow. It is still the Chat page. |
| Agents `#agents` | Search/create/edit/delete agent profiles; inspect profile/system prompt; select assigned tools; edit name, description, prompt, profile photo. Built-in profiles cannot be deleted. |
| Mesh `#mesh` | Visual peer graph, node name, peer connection, reachability, direct peer messages, and remote peer-agent conversations. |
| Tools `#tools` | Search/filter and grid/list views of registered tools; enable/disable, inspect parameters, execute manually, inspect/edit Python source, create a tool, and delete editable tools. |
| Database `#db` | Provider, model, and API-key-reference tabs; add/edit/delete and status controls. Key values themselves are environment variables and are not displayed/stored by this UI. |
| Logs `#logs` | Recent conversations and interactions; simple/full views; task/API attempt/recovery/tool detail; inspect request/response payloads. |
| Project Flow `#flow` | Historical orchestration/routing/recovery diagram, selectable conversation and interaction, event playback/step-through, and live database-table cards. |
| Playground `#playground` | Hold-to-talk transcription into an editable text box; separate recording submission for spoken reply; playback, transcript/reply, and latency timings. |

Mobile parity should preserve the full feature set while adapting layout for a
small screen: use a navigation drawer/bottom navigation, scrollable panels,
touch-friendly controls, and responsive flow/log views. Keep accessible labels,
loading/error states, and confirmation for destructive actions.

## API route inventory

All paths below are relative to the configured backend base origin. Most
successful endpoints return JSON. Errors normally use FastAPI's JSON `detail`
shape and an appropriate 4xx/5xx status.

### Health and discovery

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Serves backend static `index.html` if installed; otherwise returns a JSON “static files not yet compiled” health message. |
| GET | `/openapi.json` | FastAPI OpenAPI schema. |
| GET | `/docs` | Swagger UI for API inspection. |
| GET | `/static/{asset_path}` | Serves files from `backend/static` when that directory exists. |
| GET | `/api/auth/token` | Returns `{status, token, auth_required}`. Protect access to this endpoint at the tunnel/proxy. |
| GET | `/api/stats` | Provider/model/key/tool/conversation counts and active model count. Use for connection test. |

### Chat and conversation history

| Method | Path | Purpose / key data |
|---|---|---|
| POST | `/api/chat` | Body: `{message, mode: "agent"|"direct", agent_id?, temperature, max_turns, conversation_id?}`. Returns `success`, `response`, `error?`, `duration_ms`, `conversation_id`, and mode/agent metadata. |
| GET | `/api/conversations` | Recent conversations with IDs, title, created/updated dates, and message count. |
| POST | `/api/conversations` | Body `{title?}`; creates a conversation; returns `{id, title}`. |
| GET | `/api/conversations/{conv_id}/messages` | Loads user/assistant turns and logged tool activity. |
| PATCH | `/api/conversations/{conv_id}` | Body `{title}`; rename. |
| DELETE | `/api/conversations/{conv_id}` | Delete conversation and logged interactions. Confirm before calling. |
| GET | `/api/conversations/{conv_id}/activity?after_interaction_id={id}` | Returns latest interaction ID, tool executions, and assistant updates after the client baseline. |
| GET | `/api/conversations/{conv_id}/interactions/{interaction_id}/events` | Loads saved orchestration events for replay. |
| WebSocket | `/ws/conversations/{conv_id}/activity?after_interaction_id={id}` | Live snapshot/tool/assistant activity; send `{"type":"ping"}` for heartbeat. Use `wss://` behind HTTPS. |

### Approvals

| Method | Path | Purpose / key data |
|---|---|---|
| GET | `/api/approvals/pending` | Returns `{status, pending, count}`. Poll while an agent request is running or provide equivalent live updates. |
| POST | `/api/approvals/{approval_id}` | Body `{decision: "allow_once"|"allow_always"|"deny", reason?}`. Resolve pending approval; show command, agent, risk, and working directory before approval. |

### Agent profiles

| Method | Path | Purpose / key data |
|---|---|---|
| GET | `/api/agents` | Returns `{agents, tools}`. |
| POST | `/api/agents` | Create profile: `{name, description, system_prompt, tool_names, profile_photo?}`. |
| PUT | `/api/agents/{agent_id}` | Update the same profile fields. |
| DELETE | `/api/agents/{agent_id}` | Delete a non-protected profile. |

### Tools

| Method | Path | Purpose / key data |
|---|---|---|
| GET | `/api/tools` | Registry entries, descriptions, parameters, enabled state, agent assignments. |
| GET | `/api/tools/{tool_name}/source` | Read editable tool source and metadata. |
| PUT | `/api/tools/{tool_name}/source` | Body `{content}`; update source. |
| PUT | `/api/tools/{tool_name}/agents` | Body `{agent_ids: string[]}`; assign tools to agents. |
| PUT | `/api/tools/{tool_name}/enabled` | Body `{enabled: boolean}`. |
| POST | `/api/tools/execute` | Body `{tool_name, arguments: object}`; manually execute tool and show result/error. |
| POST | `/api/tools/create` | Body `{file_name, content, mode: "x"}`; create a new tool file. |
| DELETE | `/api/tools/{tool_name}` | Delete editable tool source; confirm first. |

### Provider/model/key-reference database

| Method | Path | Purpose / key data |
|---|---|---|
| GET/POST | `/api/providers` | List or create provider (`name`, `base_url`, `status`, `rate_limit`). |
| PUT/DELETE | `/api/providers/{provider_id}` | Edit or delete provider. |
| GET/POST | `/api/models` | List or create model (`provider_id`, `name`, status, preference, model size and rate limits). |
| PUT/DELETE | `/api/models/{model_id}` | Edit or delete model. |
| GET/POST | `/api/api-keys` | List or create API-key references (`provider_id`, `unique_name`, `env_key`, status). Values are read from environment; they are not returned. |
| PUT/DELETE | `/api/api-keys/{key_id}` | Edit or delete key reference. |
| GET | `/api/database/flow-tables` | Table/column/row data used by the Project Flow diagnostics page. |

### Logs, permissions, and undo

| Method | Path | Purpose / key data |
|---|---|---|
| GET | `/api/logs/conversations?limit={n}` | List recent conversations for logs. |
| GET | `/api/logs/conversations/{conv_id}` | Full interaction, task, API attempt, tool, and orchestration-event details. |
| GET | `/api/settings/agent` | Current trust mode, allowed file roots, and permission rules. |
| PUT | `/api/settings/agent` | Update trust mode (`auto_safe`, `ask_all`, `full_access`) and/or `allowed_roots`. |
| POST | `/api/settings/rules` | Create a persistent permission rule (scope, agent, tool, risk class, action, reason). |
| DELETE | `/api/settings/rules/{rule_id}` | Revoke permission rule. |
| GET | `/api/undo` | List saved undo snapshots. |
| POST | `/api/undo/{undo_id}` | Restore an undo snapshot; display the result and restored paths. |

### Mesh and voice playground

| Method | Path | Purpose / key data |
|---|---|---|
| GET | `/api/mesh/snapshot` | Mesh URL/status/peer graph/inbox/sent messages. |
| POST | `/api/mesh/send` | Body `{dest, msg}`; send human-to-human Mesh message. |
| POST | `/api/mesh/connect` | Body `{url}`; connect to a Mesh peer WebSocket URL. |
| POST | `/api/mesh/name` | Body `{name}`; set this Mesh node's display name. |
| POST | `/api/mesh/agent` | Body `{peer_id, message, temperature?, max_turns?, conversation_id?}`; call remote peer agent. |
| POST | `/api/playground/transcribe` | Body `{audio_base64, mime_type, language_codes?}`; returns transcript. |
| POST | `/api/playground/turn` | Body `{audio_base64, mime_type, history?, voice?, speed?, language_codes?}`; returns transcript, reply, optional audio, timings, and TTS error. |

## Recommended implementation sequence

1. Read this document and inspect current frontend behavior before coding.
2. Build the Android URL settings + persistence + connection test first.
3. Confirm the PC serves a single same-origin UI/API/WS URL through the chosen
   tunnel; test on an actual Android device/network, not only emulator
   localhost.
4. Load the complete current frontend in a WebView for highest UI fidelity, or
   implement native screens that cover every page above and call the listed
   APIs.
5. Verify HTTPS, WebSocket upgrade/reconnect, errors, pending approvals,
   rotation/process restarts, and a backend URL change.
6. Preserve approval prompts and risk details; never execute a pending
   destructive action without explicit approval.

## Repository reference

- `start.bat`: Windows launcher (backend `8000`, Vite `5173`).
- `frontend/vite.config.ts`: same-origin API/WebSocket dev proxy.
- `frontend/src/app/App.tsx`: global shell and primary pages.
- `frontend/src/modules/agents/AgentsPage.tsx`
- `frontend/src/modules/mesh/MeshPage.tsx`
- `frontend/src/modules/workflow/WorkflowPage.tsx`
- `frontend/src/modules/workflow/MasterFlowPage.tsx`
- `frontend/src/modules/playground/PlaygroundPage.tsx`
- `frontend/src/shared/lib/api.ts`: frontend API types and JSON request helper.
- `backend/api/app.py`: FastAPI app, static serving, CORS, and access middleware.
- `backend/api/routes/`: endpoint implementations.
- `backend/api/schemas.py`: request-body validation models.
