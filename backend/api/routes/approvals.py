"""
Approval API routes for Arya.

Exposes endpoints for viewing and resolving pending tool execution approvals.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.agent.permissions import ApprovalBroker, Decision

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


class ApprovalResolutionRequest(BaseModel):
    decision: str = Field(..., description="Decision: 'allow_once', 'allow_always', or 'deny'")
    agent_id: Optional[str] = None
    tool: Optional[str] = None
    risk_class: Optional[str] = None
    scope: Optional[str] = "run"
    reason: Optional[str] = None


@router.get("/pending")
def list_pending_approvals() -> Dict[str, Any]:
    """List all currently pending approvals."""
    broker = ApprovalBroker.get_instance()
    pending = broker.list_pending()
    return {
        "status": "ok",
        "pending": pending,
        "count": len(pending),
    }


@router.post("/{approval_id}")
def resolve_approval(approval_id: str, body: ApprovalResolutionRequest) -> Dict[str, Any]:
    """
    Resolve a pending approval request.
    Decisions:
    - 'allow_once' or 'allow': Allow this execution
    - 'allow_always': Allow and persist rule
    - 'deny': Deny execution
    """
    broker = ApprovalBroker.get_instance()
    dec = body.decision.lower().strip()

    allowed_decisions = {"allow", "allow_once", "allow_always", "deny", "reject"}
    if dec not in allowed_decisions:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid decision '{body.decision}'. Allowed: allow_once, allow_always, deny.",
        )

    broker_decision = {
        "allow": "allow_once",
        "reject": "deny",
    }.get(dec, dec)
    resolved = broker.resolve(
        req_id=approval_id,
        decision=broker_decision,
        note=body.reason,
    )

    if not resolved:
        raise HTTPException(
            status_code=404,
            detail=f"Approval request '{approval_id}' not found or already resolved/timed out.",
        )

    return {
        "status": "ok",
        "approval_id": approval_id,
        "decision": Decision.DENY if broker_decision == "deny" else Decision.ALLOW,
        "allow_always": (dec == "allow_always"),
    }
