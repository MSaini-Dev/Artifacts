# Arya Online

This branch serves the React UI and FastAPI from one HTTPS origin. It keeps Chat, cloud Workspace tools, agent settings, activity, and logs. The `offline` branch keeps local models, Piper, Coqui, the Voice Playground, and machine tooling.

## Deploy the online branch

1. Build the repository-root `Dockerfile`. Set the service to one replica and use the platform's HTTPS URL. Use `/healthz` for the health probe.
2. Set `ARYA_ONLINE_ORIGIN` to the exact public HTTPS origin, such as `https://your-arya.example.com`, and `ARYA_ONLINE_PASSWORD` to a unique passphrase of at least 12 characters. The server refuses to start with missing or weak configuration.
3. Add a fresh cloud provider key, such as `API_KEY_GEMINI_MAIN` or `API_KEY_GROQ_MAIN`, through the hosting platform's secret settings. Configure the desired remote model in Arya when needed.
4. Mount a writable persistent volume at `/data` if chat history, model settings, and Google OAuth state should survive restarts. Without a persistent volume, the service can lose this data when redeployed. Start with a new hosted database.

For Google Workspace, provision a separate OAuth grant privately and put the resulting credential file in the writable runtime storage named by `GOOGLE_WORKSPACE_TOKEN_PATH`. Never commit or include OAuth files in the image. Hosted tools support cloud operations, including Drive search and text uploads, Gmail text messages, Google Tasks, and Sheets. Access to the server's files, shell, browser, and desktop is excluded.

The sign-in page requires one password. Session and rotating refresh cookies are Secure, HttpOnly, and SameSite=Strict. Requests that change state and WebSocket handshakes check the exact configured origin. Login attempts are rate-limited. Active sessions are process-local and expire on a restart. The health probe only returns a constant status.

The image uses hash-based routing and the static recovery parser. It does not install Torch, Sentence Transformers, Laya, Piper, or Coqui. Node runs only during the build. A single Uvicorn worker and a concurrency limit keep the runtime lightweight. Actual memory consumption depends on traffic and the hosting platform.

See [.env.example](.env.example) for setting names. Keep real secrets in the host's secret manager.
