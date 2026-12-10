# Hosted Brain Studio

The desktop and hosted builds use the same React entry point (`frontend/src/main.tsx`), App, hash routes, styles, chat bubbles and Flow diagram. Direct model is the default chat mode. It submits text to a same-origin Vercel Function. The separate Guided recovery mode previews the router decision reached when its static parser returns UNKNOWN. Users pick a one-minute cooldown scope and confirm the preview. No route or database state changes. Messages live in React state for the current tab. Tools, database, logs and Mesh show their own desktop layouts with private data and operations unavailable.

## Vercel

Use branch `deploy/artifacts-lite`, root **frontend**, Vite, Node 24.x, install `npm ci`, build `npm run build -- --mode hosted`, output **dist**. Set the public build variable `VITE_PUBLIC_API_ORIGIN=https://artifacts-lite-guide-production.up.railway.app`. Rebuild after changing the origin. The build uses only this public URL. Desktop builds continue to use `npm run build`.

### Enable remote chat only after verifying free access

Keep Vercel Authentication enabled for **All Deployments**. Until the account owner verifies a Free organization and configures its credentials, leave `HOSTED_LLM_ENABLED` unset or `false`. The function then returns 503 before any external request. All settings below are server-only. Never prefix them with `VITE_`.

For Groq, verify that the issuing Groq organization explicitly shows **Free**. The API cannot establish the organization’s billing plan from a chat response. [Groq Free Plan limits](https://console.groq.com/docs/rate-limits)

| Vercel Production variable | Groq configuration |
|---|---|
| `HOSTED_LLM_PROVIDER` | `groq` |
| `HOSTED_LLM_MODEL` | `openai/gpt-oss-20b` |
| `GROQ_API_KEY` | Enter directly in Vercel Environment Variables as **Sensitive**, **Production only**. Never paste it into chat or commit it. |
| `HOSTED_LLM_ENABLED` | Set to `true` only after verifying the Free account, then redeploy. |

The alternative AI Gateway configuration requires `HOSTED_LLM_PROVIDER=gateway` and `HOSTED_LLM_MODEL=nvidia/nemotron-3.5-lightning-free`. It uses the Vercel deployment's OIDC token, or an optional Sensitive Production `AI_GATEWAY_API_KEY`. The function checks the public catalog for zero input and output prices before each completion. Account eligibility is separate. The reported account check returned 403 requiring a payment method. Leave this option disabled pending eligibility. Each request uses exactly one configured provider.

`POST /api/chat` accepts same-origin JSON such as `{"messages":[{"role":"user","content":"Describe a triangle."}]}` and returns `{"reply":"…"}` or a non-2xx `{"error":"…"}`. Only alternating user and assistant text is accepted. Limits are nine messages, 4,000 characters per message, a 32 KiB request, 512 completion tokens and a 25-second provider timeout. Chat renders replies as text. Switching modes starts a fresh conversation and keeps guided recovery data separate from model context.

## Railway

The **complete standalone Bun function source** is [backend/server.mjs](backend/server.mjs). Deploy that file directly, or run `bun server.mjs` from `hosted/backend`. It starts the HTTP server on Railway's PORT. There are no package dependencies. The Dockerfile is an alternative Node entry with a 96 MiB V8 heap limit. Configure `FRONTEND_ORIGIN=https://artifacts-lite.vercel.app` (also the default). Browser requests omit credentials and only this exact origin is allowed. Normal model chat uses Vercel exclusively.

| GET path | Response |
|---|---|
| `/health` | JSON status |
| `/api/recovery` | Example of an unclassified provider error and three labeled choices |
| `/api/recovery/{model,provider,key}` | Confirmation question for the selected scope |
| `/api/recovery/{model,provider,key}/confirm` | Explanation of the selected router action |

Recovery responses contain `message` and `choices: [{value, label}]`. A terminal response has empty choices. Additional paths and methods are rejected.

## Local verification

1. From the repository root, run `node --test hosted/tests/hosted-chat.test.mjs hosted/backend/server.test.mjs` after installing frontend dependencies. Change to `hosted/backend`. Start the backend there with `PORT=3100 FRONTEND_ORIGIN=http://127.0.0.1:3101 node server.mjs`.
2. In `frontend`, run `VITE_PUBLIC_API_ORIGIN=http://127.0.0.1:3100 npm run build -- --mode hosted`, then `python -m http.server 3101 --bind 127.0.0.1 --directory dist`.
3. With Python Playwright installed, run `python hosted/tests/browser_smoke.py http://127.0.0.1:3101` from the repository root. Optionally pass a screenshot path as the second argument. Set CHROMIUM_PATH to select a system Chromium.

[Chromium capture of Chat](evidence/brain-studio-chat.png)
