# Brain Studio hosted session planner

The hosted release asks visitors to choose a focus session or a work review, choose a duration, and confirm before displaying an agenda. The browser needs a connection. Choices are fixed identifiers. The service stores no history and performs no actions on the visitor’s behalf.

## Railway backend

Select the release branch, set the service root to `/hosted/backend` and the config file path to `/hosted/backend/railway.toml`. Build with the included Dockerfile. Its start command is `node --max-old-space-size=96 server.mjs`. Railway supplies `PORT`. Set `FRONTEND_ORIGIN` to the exact public Vercel HTTPS origin, without a trailing slash. Health check: `GET /health`. This service needs no account keys, volumes, model downloads or package installation.

## Vercel frontend

Use the same branch with root `hosted/frontend`, framework preset Other, build command `node build.mjs`, output directory `dist`. Set the build variable `PUBLIC_API_ORIGIN` to the exact public Railway HTTPS origin and rebuild after changing it. The static build publishes only this public origin and the UI. Browser requests omit credentials. An unconfigured or mismatched browser origin is rejected. A preview URL needs its own matching backend configuration.

## Local check

From `hosted/backend`, run `node --test server.test.mjs`. Start the service with `PORT=3100 FRONTEND_ORIGIN=http://127.0.0.1:3101 node --max-old-space-size=96 server.mjs`. From `hosted/frontend`, run `PUBLIC_API_ORIGIN=http://127.0.0.1:3100 node build.mjs`, then `python -m http.server 3101 --bind 127.0.0.1 --directory dist`. Open the frontend at `http://127.0.0.1:3101`.

## Guided API

`GET /api/guide` returns a question and labeled choices. Append the selected choice value as a path segment to retrieve the next screen. Example: `/api/guide/focus/10` asks for confirmation; `/api/guide/focus/10/confirm` returns three timed steps. Going back requests the previous path. All responses are stateless. The Docker image copies only the hosted server, and the static site includes only its own assets. Desktop setup and launch commands remain in the repository README.

With Python Playwright and Chromium installed on a test machine, run `python hosted/tests/browser_smoke.py http://127.0.0.1:3101` from the repository root against the two local services. Set `CHROMIUM_PATH` if using a system Chromium executable.
