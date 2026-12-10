"""Same-origin, password-protected application for the online branch."""

import os
from contextlib import asynccontextmanager, closing
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.agent.brain_langchain.api_manager.db_updater import (
    get_connection,
    init_database,
    seed_default_data,
    update_api_keys,
)
from backend.tools.features import load_registry, refresh_tools_registry

from .online_auth import OnlineAuth, OnlineAuthMiddleware, router as auth_router
from .routes import agents, approvals, chat, conversations, database, logs


ROOT = Path(__file__).resolve().parents[2]
FRONTEND = Path(os.environ.get("ARYA_FRONTEND_DIST", ROOT / "frontend" / "dist"))


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.online_auth.configure()
    init_database()
    with closing(get_connection()) as connection:
        has_providers = connection.execute("SELECT 1 FROM providers LIMIT 1").fetchone()
    if has_providers:
        update_api_keys()
    else:
        seed_default_data()
    refresh_tools_registry()
    yield


def serve_index(request: Request):
    page = request.app.state.frontend / "index.html"
    if not page.is_file():
        raise HTTPException(503, "Build the frontend before starting the online server.")
    return FileResponse(page)


def favicon(request: Request):
    path = request.app.state.frontend / "favicon.svg"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path)


def list_tools():
    return load_registry()["tools"]


def create_app(frontend: Path = FRONTEND) -> FastAPI:
    application = FastAPI(title="Brain Studio UI Server", docs_url=None, redoc_url=None, lifespan=lifespan)
    application.state.frontend = frontend
    application.state.online_auth = OnlineAuth()
    application.add_middleware(OnlineAuthMiddleware, auth=application.state.online_auth)
    application.include_router(auth_router)
    for module in (database, agents, conversations, chat, logs, approvals):
        application.include_router(module.router)
    if (frontend / "assets").is_dir():
        application.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")
    application.add_api_route("/", serve_index, methods=["GET"])
    application.add_api_route("/favicon.svg", favicon, methods=["GET"], include_in_schema=False)
    application.add_api_route("/api/tools", list_tools, methods=["GET"])
    return application


app = create_app()
