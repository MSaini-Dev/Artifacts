FROM node:22-bookworm-slim AS frontend-build
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 PORT=8000 DB_PATH=/data/API_Store.db \
    LOG_FILE=/data/api_caller.log LAYA_AUDIT_CSV=/data/parser-audit.csv \
    ARYA_TOOLS_REGISTRY_PATH=/data/tools_registry.json ARYA_MEMORY_VAULT_PATH=/data/memory \
    GOOGLE_WORKSPACE_TOKEN_PATH=/data/google_workspace_token.json
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && useradd --uid 10001 --home-dir /data --no-create-home arya \
    && mkdir -p /data && chown arya:arya /data
COPY backend/ ./backend/
COPY --from=frontend-build /build/frontend/dist ./frontend/dist
USER arya
EXPOSE 8000
CMD ["python", "-m", "backend.run_server"]
