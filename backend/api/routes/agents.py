"""Agents API endpoints."""

from fastapi import APIRouter

from ..shared import (
    Any,
    Dict,
    HTTPException,
    base64,
    delete_agent_profile,
    get_agent_profile,
    list_agent_profiles,
    load_registry,
    re,
    save_agent_profile,
)

from ..schemas import (
    AgentProfileRequest,
)


router = APIRouter()

def _validated_agent_profile(req: AgentProfileRequest) -> Dict[str, Any]:
    tool_names = list(dict.fromkeys(name.strip() for name in req.tool_names if name.strip()))
    if "*" in tool_names and tool_names != ["*"]:
        raise HTTPException(status_code=400, detail="'*' must be the only selected tool.")

    available_tools = load_registry(force=True).get("tools", {})
    unknown_tools = [name for name in tool_names if name != "*" and name not in available_tools]
    if unknown_tools:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown tool name(s): {', '.join(unknown_tools)}",
        )

    photo = req.profile_photo
    if photo:
        match = re.fullmatch(
            r"data:image/(?:png|jpeg|webp|gif);base64,([A-Za-z0-9+/]*={0,2})",
            photo,
        )
        if not match:
            raise HTTPException(status_code=400, detail="Profile photo must be a PNG, JPEG, WebP, or GIF image.")
        try:
            decoded = base64.b64decode(match.group(1), validate=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Profile photo data is invalid.") from exc
        if len(decoded) > 2 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Profile photo must be 2 MB or smaller.")

    return {
        "name": req.name.strip(),
        "description": req.description.strip(),
        "system_prompt": req.system_prompt,
        "tool_names": tool_names,
        "profile_photo": photo,
    }


@router.get("/api/agents")
def list_agents():
    """Return saved agent profiles and the current registered tool catalog."""
    profiles = list_agent_profiles()
    registry = load_registry(force=True).get("tools", {})
    return {
        "agents": profiles,
        "tools": [
            {
                "name": name,
                "description": info.get("description", ""),
                "enabled": info.get("enabled", True),
                "status": info.get("status", "unknown"),
            }
            for name, info in sorted(registry.items())
            if isinstance(info, dict)
        ],
    }


@router.post("/api/agents")
def create_agent(req: AgentProfileRequest):
    try:
        return save_agent_profile(_validated_agent_profile(req))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not create agent profile: {exc}") from exc


@router.put("/api/agents/{agent_id}")
def update_agent(agent_id: str, req: AgentProfileRequest):
    if get_agent_profile(agent_id) is None:
        raise HTTPException(status_code=404, detail=f"Agent profile '{agent_id}' was not found.")
    try:
        return save_agent_profile(_validated_agent_profile(req), profile_id=agent_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not update agent profile: {exc}") from exc


@router.delete("/api/agents/{agent_id}")
def remove_agent(agent_id: str):
    try:
        if not delete_agent_profile(agent_id):
            raise HTTPException(status_code=404, detail=f"Agent profile '{agent_id}' was not found.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"success": True}

__all__ = [
    "list_agents",
    "create_agent",
    "update_agent",
    "remove_agent",
    "_validated_agent_profile",
]
