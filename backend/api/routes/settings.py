"""
Settings API routes for Arya agent runtime and permissions.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.agent.permissions import (
    TrustMode,
    add_rule,
    get_allowed_roots,
    get_trust_mode,
    list_rules,
    revoke_rule,
    set_allowed_roots,
    set_trust_mode,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])


class AgentSettingsUpdateRequest(BaseModel):
    trust_mode: Optional[str] = Field(None, description="Trust mode: auto_safe, ask_all, full_access")
    allowed_roots: Optional[List[str]] = Field(None, description="List of allowed directory roots")


class PermissionRuleCreateRequest(BaseModel):
    scope: str = Field("persistent", description="Scope: run, session, persistent")
    agent_id: Optional[str] = None
    tool: Optional[str] = None
    risk_class: Optional[str] = None
    action: str = Field("allow", description="allow or deny")
    reason: Optional[str] = None


@router.get("/agent")
def get_agent_settings() -> Dict[str, Any]:
    """Retrieve current agent trust mode, allowed roots, and active permission rules."""
    mode = get_trust_mode()
    roots = [str(r) for r in get_allowed_roots()]
    rules = list_rules()
    return {
        "status": "ok",
        "trust_mode": mode,
        "allowed_roots": roots,
        "rules": rules,
    }


@router.put("/agent")
def update_agent_settings(body: AgentSettingsUpdateRequest) -> Dict[str, Any]:
    """Update agent trust mode or allowed roots."""
    if body.trust_mode is not None:
        try:
            set_trust_mode(body.trust_mode)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail=str(exc),
            )

    if body.allowed_roots is not None:
        set_allowed_roots(body.allowed_roots)

    return {
        "status": "ok",
        "trust_mode": get_trust_mode(),
        "allowed_roots": [str(r) for r in get_allowed_roots()],
    }


@router.post("/rules")
def create_permission_rule(body: PermissionRuleCreateRequest) -> Dict[str, Any]:
    """Create a persistent permission rule."""
    rule_id = add_rule(
        scope=body.scope,
        agent_id=body.agent_id,
        tool=body.tool,
        risk_class=body.risk_class,
        action=body.action,
        reason=body.reason or "Created via settings API",
    )
    return {"status": "ok", "rule_id": rule_id}


@router.delete("/rules/{rule_id}")
def delete_permission_rule(rule_id: str) -> Dict[str, Any]:
    """Revoke a permission rule."""
    success = revoke_rule(rule_id)
    if not success:
        raise HTTPException(status_code=404, detail=f"Rule {rule_id} not found.")
    return {"status": "ok", "revoked": rule_id}
