# Hosted Brain Studio

The desktop and hosted builds use the same React entry point (`frontend/src/main.tsx`), App, hash routes, styles, chat bubbles and Flow diagram. Chat previews the router decision reached when its static parser returns UNKNOWN. Users pick a one-minute cooldown scope and confirm the preview. No route or database state changes. Messages live in React state for the current tab. Tools, database, logs and Mesh show their own desktop layouts with private data and operations unavailable.

## Vercel

Use branch `deploy/artifacts-lite`, root **frontend**, Vite, Node 24.x, install `npm ci`, build `npm run build -- --mode hosted`, output **dist**. Set the public build variable `VITE_PUBLIC_API_ORIGIN=https://artifacts-lite-guide-production.up.railway.app`. Rebuild after changing the origin. The build uses only this public URL. Desktop builds continue to use `npm run build`.

## Railway

The **complete standalone Bun function source** is [backend/server.mjs](backend/server.mjs). Deploy that file directly, or run `bun server.mjs` from `hosted/backend`. It starts the HTTP server on Railway's PORT. There are no package dependencies. The Dockerfile is an alternative Node entry with a 96 MiB V8 heap limit. Configure `FRONTEND_ORIGIN=https://artifacts-lite.vercel.app` (also the default). Browser requests omit credentials and only this exact origin is allowed. Deploy the backend before verifying the new frontend.

| GET path | Response |
|---|---|
| `/health` | JSON status |
| `/api/recovery` | Example of an unclassified provider error and three labeled choices |
| `/api/recovery/{model,provider,key}` | Confirmation question for the selected scope |
| `/api/recovery/{model,provider,key}/confirm` | Explanation of the selected router action |

Recovery responses contain `message` and `choices: [{value, label}]`. A terminal response has empty choices. Additional paths and methods are rejected.

## Local verification

1. Run `node --test server.test.mjs` in `hosted/backend`. Start the backend there with `PORT=3100 FRONTEND_ORIGIN=http://127.0.0.1:3101 node server.mjs`.
2. In `frontend`, run `VITE_PUBLIC_API_ORIGIN=http://127.0.0.1:3100 npm run build -- --mode hosted`, then `python -m http.server 3101 --bind 127.0.0.1 --directory dist`.
3. With Python Playwright installed, run `python hosted/tests/browser_smoke.py http://127.0.0.1:3101` from the repository root. Optionally pass a screenshot path as the second argument. Set CHROMIUM_PATH to select a system Chromium.

[Chromium capture of Chat](evidence/brain-studio-chat.png)
