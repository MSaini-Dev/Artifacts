"""Compatibility facade for the modular backend API.

New route definitions live in :mod:`backend.api`; this module preserves the
legacy import surface used by scripts, tests, and existing integrations.
"""

import os
import sys
from pathlib import Path
import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.api.app import app, protect_remote_api, serve_index
from backend.api.shared import *  # noqa: F401,F403 - preserve legacy imports
from backend.api.shared import (
    _api_bind_host,
    _clean_user_message,
    _extract_user_text,
    _find_main_func,
    _load_module,
    _load_api_call_interactions,
    _looks_like_tool_call,
    _mesh_api_url,
    _mesh_request,
    _remote_agent_url,
)
from backend.api.schemas import *  # noqa: F401,F403 - preserve request schema imports
from backend.api.routes.agents import *  # noqa: F401,F403
from backend.api.routes.chat import *  # noqa: F401,F403
from backend.api.routes.conversations import *  # noqa: F401,F403
from backend.api.routes.database import *  # noqa: F401,F403
from backend.api.routes.logs import *  # noqa: F401,F403
from backend.api.routes.mesh import *  # noqa: F401,F403
from backend.api.routes.playground import *  # noqa: F401,F403
from backend.api.routes.tools import *  # noqa: F401,F403
from backend.api.routes import mesh as _mesh_routes


def get_mesh_snapshot():
    return _mesh_routes._get_mesh_snapshot(_mesh_request)


def send_mesh_message(req: MeshMessageRequest):
    return _mesh_routes._send_mesh_message(req, _mesh_request)


def call_peer_agent(req: MeshAgentRequest):
    return _mesh_routes._call_peer_agent(req, _mesh_request, requests.post)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.server:app",
        host=_api_bind_host(),
        port=int(os.environ.get("PORT", "8000")),
        reload=True,
    )
