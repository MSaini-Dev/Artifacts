"""Fixed tool: search profile-allowed tools by keyword."""

from __future__ import annotations

from typing import Any, Dict, List

from backend.tools.envelope import make_envelope
from backend.tools.features import load_registry


def find_tools(query: str, agent_id: str = "") -> Dict[str, Any]:
    """Search tools allowed for the calling agent's profile by keyword and unlock them for this task."""
    q = (query or "").strip().lower()
    if not q:
        return make_envelope(400, "query must be a non-empty string")

    registry = load_registry(force=False).get("tools", {})
    allowed_set = set()
    try:
        from backend.agent.agent_profiles import get_agent_profile

        profile = get_agent_profile(agent_id) if agent_id else None
        if profile:
            names = profile.get("tool_names") or []
            if names == ["*"]:
                allowed_set = None
            else:
                allowed_set = set(names)
    except Exception:
        allowed_set = set()

    matches: List[Dict[str, str]] = []
    for name, info in sorted(registry.items()):
        if not isinstance(info, dict) or info.get("status") != "valid" or info.get("enabled") is False:
            continue
        if info.get("deprecated"):
            continue
        if allowed_set is not None and name not in allowed_set:
            continue
        desc = (info.get("description") or "").splitlines()[0] if info.get("description") else ""
        if q in name.lower() or q in desc.lower():
            matches.append({"name": name, "description": desc[:160]})

    return make_envelope(200, f"Found {len(matches)} matching tool(s)", matches)
