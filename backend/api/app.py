"""FastAPI application setup and non-API static serving."""

import logging
import secrets
from pathlib import Path
from typing import List

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .shared import STATIC_DIR, hmac, ipaddress, os
from .routes import (
    agents,
    approvals,
    chat,
    conversations,
    database,
    logs,
    mesh,
    playground,
    settings,
    tools,
    undo,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Session Token Management (X-Arya-Token)
# ---------------------------------------------------------------------------
ARYA_TOKEN_FILE = Path(".arya_token")


def _get_or_create_session_token() -> str:
    env_token = os.environ.get("ARYA_SESSION_TOKEN")
    if env_token:
        return env_token.strip()
    if ARYA_TOKEN_FILE.exists():
        try:
            stored = ARYA_TOKEN_FILE.read_text(encoding="utf-8").strip()
            if stored:
                return stored
        except Exception:
            pass
    new_token = secrets.token_hex(24)
    try:
        ARYA_TOKEN_FILE.write_text(new_token, encoding="utf-8")
    except Exception:
        pass
    return new_token


ARYA_SESSION_TOKEN = _get_or_create_session_token()

app = FastAPI(title="Brain Studio UI Server", version="1.0.0")

# ---------------------------------------------------------------------------
# CORS Configuration (Restricted to Localhost and Configured Origins)
# ---------------------------------------------------------------------------
configured_origins_raw = os.environ.get("ALLOWED_ORIGINS", "")
allowed_origins: List[str] = [
    o.strip() for o in configured_origins_raw.split(",") if o.strip()
]
if not allowed_origins:
    allowed_origins = [
        "http://localhost:3000",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Security & Access Control Middlewares
# ---------------------------------------------------------------------------
@app.middleware("http")
async def security_and_access_middleware(request: Request, call_next):
    client_host = request.client.host if request.client else ""
    try:
        is_loopback = ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        is_loopback = False

    # 1. Mesh Agent Token for remote non-loopback requests
    if not is_loopback:
        expected_mesh_token = os.environ.get("MESH_AGENT_TOKEN", "")
        supplied_mesh_token = request.headers.get("X-Mesh-Agent-Token", "")
        if (
            not expected_mesh_token
            or not supplied_mesh_token
            or not hmac.compare_digest(supplied_mesh_token, expected_mesh_token)
        ):
            return JSONResponse(
                {"detail": "Remote API access requires a valid MESH_AGENT_TOKEN"},
                status_code=403,
            )

    # 2. X-Arya-Token protection for sensitive endpoints
    sensitive_prefixes = (
        "/api/chat",
        "/api/approvals",
        "/api/settings",
        "/api/undo",
    )
    path = request.url.path
    if any(path.startswith(prefix) for prefix in sensitive_prefixes):
        supplied_arya_token = request.headers.get("X-Arya-Token", "")
        token_auth_mode = os.environ.get("ARYA_TOKEN_AUTH", "optional").lower().strip()
        is_token_valid = (
            bool(supplied_arya_token)
            and hmac.compare_digest(supplied_arya_token, ARYA_SESSION_TOKEN)
        )

        if token_auth_mode in ("strict", "true", "required") and not is_token_valid:
            return JSONResponse(
                {"detail": "Access to sensitive endpoint requires a valid X-Arya-Token"},
                status_code=401,
            )
        elif not is_token_valid:
            logger.debug("Request to %s without valid X-Arya-Token (dev mode)", path)

    return await call_next(request)


# Backward compatibility alias
protect_remote_api = security_and_access_middleware


# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------
for route_module in (
    database,
    tools,
    agents,
    conversations,
    mesh,
    playground,
    chat,
    logs,
    approvals,
    settings,
    undo,
):
    app.include_router(route_module.router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return JSONResponse({"status": "healthy", "message": "Frontend static files not yet compiled"})
    return FileResponse(str(index_file))


@app.get("/api/auth/token")
def get_session_token_info():
    """Returns whether session token is active and the current token for localhost clients."""
    return {
        "status": "ok",
        "token": ARYA_SESSION_TOKEN,
        "auth_required": os.environ.get("ARYA_TOKEN_AUTH", "optional").lower().strip() in ("strict", "true", "required"),
    }
