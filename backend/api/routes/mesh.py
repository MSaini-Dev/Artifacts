"""Mesh API endpoints."""

from fastapi import APIRouter

from ..shared import (
    HTTPException,
    _mesh_request,
    _remote_agent_url,
    os,
    requests,
    urlsplit,
)

from ..schemas import (
    MeshAgentRequest,
    MeshConnectRequest,
    MeshMessageRequest,
    MeshNameRequest,
)


router = APIRouter()

@router.get("/api/mesh/snapshot")
def get_mesh_snapshot():
    return _get_mesh_snapshot(_mesh_request)


def _get_mesh_snapshot(mesh_request):
    return {
        "mesh_api_url": os.environ.get("MESH_API_URL", "http://127.0.0.1:8766"),
        "status": mesh_request("/status"),
        "inbox": mesh_request("/inbox"),
        "sent": mesh_request("/sent"),
    }


@router.post("/api/mesh/send")
def send_mesh_message(req: MeshMessageRequest):
    return _send_mesh_message(req, _mesh_request)


def _send_mesh_message(req: MeshMessageRequest, mesh_request):
    return mesh_request("/send", "POST", {"dest": req.dest, "msg": req.msg})


@router.post("/api/mesh/connect")
def connect_mesh_peer(req: MeshConnectRequest):
    parsed = urlsplit(req.url.strip())
    if parsed.scheme not in ("ws", "wss") or not parsed.hostname or parsed.port is None:
        raise HTTPException(status_code=400, detail="Peer URL must look like ws://<laptop-ip>:8765")
    return _mesh_request("/connect", "POST", {"url": req.url.strip()})


@router.post("/api/mesh/name")
def set_mesh_name(req: MeshNameRequest):
    return _mesh_request("/name", "POST", {"name": req.name.strip()})


@router.post("/api/mesh/agent")
def call_peer_agent(req: MeshAgentRequest):
    return _call_peer_agent(req, _mesh_request)


def _call_peer_agent(req: MeshAgentRequest, mesh_request, post_request=None):
    token = os.environ.get("MESH_AGENT_TOKEN", "")
    if not token:
        raise HTTPException(
            status_code=503,
            detail="Set MESH_AGENT_TOKEN on every laptop before calling a remote agent",
        )

    status = mesh_request("/status")
    graph = status.get("graph", {})
    if not isinstance(graph, dict) or req.peer_id == status.get("self_id"):
        raise HTTPException(status_code=400, detail="Select a remote Mesh peer")
    peer = graph.get(req.peer_id)
    if not isinstance(peer, dict):
        raise HTTPException(status_code=404, detail="Selected peer is not in the Mesh network")

    agent_url = _remote_agent_url(peer)
    try:
        response = (post_request or requests.post)(
            agent_url,
            headers={"X-Mesh-Agent-Token": token},
            json={
                "message": req.message,
                "mode": "agent",
                "temperature": req.temperature,
                "max_turns": req.max_turns,
                "conversation_id": req.conversation_id,
            },
            timeout=(5, 300),
        )
    except requests.RequestException as error:
        raise HTTPException(
            status_code=502,
            detail=f"Could not reach the selected peer's agent at {agent_url}: {error}",
        ) from error

    try:
        result = response.json()
    except ValueError as error:
        raise HTTPException(
            status_code=502,
            detail=f"The selected peer's agent returned an invalid response (HTTP {response.status_code})",
        ) from error

    if not response.ok:
        detail = result.get("detail") or result.get("error") if isinstance(result, dict) else None
        raise HTTPException(
            status_code=response.status_code,
            detail=detail or "The selected peer's agent request failed",
        )
    return result

__all__ = [
    "get_mesh_snapshot",
    "send_mesh_message",
    "connect_mesh_peer",
    "set_mesh_name",
    "call_peer_agent",
]
