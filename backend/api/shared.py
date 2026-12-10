"""Shared backend dependencies and helpers used by API route modules."""

import inspect
import base64
import hmac
import ipaddress
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit
import requests
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage

# Add the repository root so package imports also work when launched as a script.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"

from backend.agent.brain_langchain.api_manager.db_updater import (
    DEFAULT_DB_FILE,
    get_connection,
    init_database,
    update_api_keys,
)

from backend.agent.brain_langchain.api_manager.sqlite_logger import (
    get_db_connection,
    init_logging_schema,
    conversation_scope,
    interactive_scope,
    create_conversation,
    update_conversation,
    update_interactive,
    _looks_like_tool_call,
)

from backend.agent.brain_langchain.api_manager.activity_stream import (
    register_client,
    unregister_client,
)

from backend.agent.brain_langchain import BrainChatModel

from backend.agent.single_agent import call_agent

from backend.agent.agent_profiles import (
    delete_agent_profile,
    get_agent_profile,
    list_agent_profiles,
    remove_tool_from_agent_profiles,
    save_agent_profile,
    set_tool_agent_assignments,
)

from backend.tools.features import (
    get_langchain_tools,
    load_registry,
    refresh_tools_registry,
    create_tool,
    update_tool_enabled,
    _load_module,
    _find_main_func,
    delete_tool_file,
    get_tool_source,
    update_tool_source,
)

def _api_bind_host() -> str:
    return os.environ.get("HOST") or (
        "0.0.0.0" if os.environ.get("MESH_AGENT_TOKEN") else "127.0.0.1"
    )

def _mesh_api_url(path: str) -> str:
    base_url = os.environ.get("MESH_API_URL", "http://127.0.0.1:8766").rstrip("/")
    return f"{base_url}/{path.lstrip('/')}"

def _mesh_request(path: str, method: str = "GET", payload: Optional[dict] = None) -> Any:
    try:
        response = requests.request(
            method,
            _mesh_api_url(path),
            json=payload,
            timeout=5,
        )
    except requests.RequestException as error:
        raise HTTPException(
            status_code=502,
            detail=f"Could not reach the local Mesh node at {os.environ.get('MESH_API_URL', 'http://127.0.0.1:8766')}: {error}",
        ) from error

    try:
        result = response.json()
    except ValueError as error:
        raise HTTPException(status_code=502, detail="Mesh node returned an invalid response") from error

    if not response.ok:
        detail = result.get("error") if isinstance(result, dict) else None
        raise HTTPException(status_code=response.status_code, detail=detail or "Mesh node request failed")
    return result

def _remote_agent_url(peer: dict) -> str:
    address = peer.get("addr")
    if not isinstance(address, str):
        raise HTTPException(status_code=400, detail="Selected peer has no reachable Mesh address")

    parsed = urlsplit(address)
    if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="Selected peer has an invalid Mesh address")

    try:
        agent_port = int(os.environ.get("MESH_AGENT_PORT", "8000"))
    except ValueError as error:
        raise HTTPException(status_code=500, detail="MESH_AGENT_PORT must be a valid port number") from error
    if not 1 <= agent_port <= 65535:
        raise HTTPException(status_code=500, detail="MESH_AGENT_PORT must be between 1 and 65535")

    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    scheme = "https" if parsed.scheme == "wss" else "http"
    return urlunsplit((scheme, f"{host}:{agent_port}", "/api/chat", "", ""))

def _clean_user_message(content: Any) -> str:
    """Unwrap Arya task templates or transcript labels accidentally stored inside a user message."""
    if not content:
        return ""
    text = str(content).strip()

    # Arya specialist-task prompt wrapper:
    # "Goal:\n<user goal>\n\nConcrete inputs and upstream artifacts:..."
    goal_match = re.search(
        r"(?:^|\n)\s*Goal:\s*\n?(.*?)(?:\n\s*Concrete inputs and upstream artifacts:|\n\s*Constraints:|\Z)",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if goal_match and goal_match.group(1).strip():
        text = goal_match.group(1).strip()

    # Arya final-response prompt wrapper:
    # "User request:\n<user request>\n\nStructured execution results:..."
    user_req_match = re.search(
        r"(?:^|\n)\s*User request:\s*\n?(.*?)(?:\n\s*Structured execution results:|\Z)",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if user_req_match and user_req_match.group(1).strip():
        text = user_req_match.group(1).strip()

    # Planning prompt: 'Request:\n...'
    plan_match = re.search(
        r"(?:^|\n)\s*Request:\s*\n?(.*?)(?:\Z)",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if plan_match and "execution plan" in text.lower() and plan_match.group(1).strip():
        text = plan_match.group(1).strip()

    # Prior conversation context wrapper:
    # "Prior conversation context:\n...\n\nCurrent user request:\n<message>"
    curr_req_match = re.search(
        r"(?:^|\n)\s*Current user request:\s*\n?(.*)",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if curr_req_match and curr_req_match.group(1).strip():
        text = curr_req_match.group(1).strip()

    # Standard User: transcript markers
    user_labels = list(re.finditer(r"(?m)^\s*User:\s*", text))
    if user_labels:
        text = text[user_labels[-1].end():].strip()

    while re.match(r"^User:\s*", text, flags=re.IGNORECASE):
        text = re.sub(r"^User:\s*", "", text, count=1, flags=re.IGNORECASE).strip()

    return text

def _extract_user_text(payload: Any) -> str:
    """Extract the latest user message from structured or flattened chat payloads."""
    if not payload:
        return ""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception:
            return _clean_user_message(payload)
        if isinstance(payload, str):
            return _clean_user_message(payload)
    if isinstance(payload, dict):
        messages = payload.get("messages")
        if isinstance(messages, list):
            for message in reversed(messages):
                if isinstance(message, dict) and message.get("role") == "user":
                    content = message.get("content")
                    if content:
                        return _clean_user_message(content)
        if payload.get("user_prompt"):
            return _clean_user_message(payload["user_prompt"])
        if payload.get("prompt"):
            return _clean_user_message(payload["prompt"])
    return ""

def _load_api_call_interactions(conn: Any, conversation_id: int) -> List[List[Dict[str, Any]]]:
    rows = conn.execute(
        """
        SELECT * FROM API_Call_Log
        WHERE Conversation_Id = ?
        ORDER BY Interaction_Id ASC, Iteration_Id ASC, API_Call_Id ASC
        """,
        (conversation_id,),
    ).fetchall()
    interactions: Dict[int, List[Dict[str, Any]]] = {}
    for row in rows:
        interactions.setdefault(row["Interaction_Id"], []).append(dict(row))
    return list(interactions.values())
