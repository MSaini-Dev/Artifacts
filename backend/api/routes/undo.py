"""
Undo API routes for Arya.

Exposes endpoints for viewing undo snapshots and rolling back changes.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, HTTPException

from backend.agent.permissions import list_undo_snapshots, restore_undo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/undo", tags=["undo"])


@router.get("")
def get_undo_history() -> Dict[str, Any]:
    """List recent undo snapshots."""
    snapshots = list_undo_snapshots()
    return {
        "status": "ok",
        "snapshots": snapshots,
        "count": len(snapshots),
    }


@router.post("/{undo_id}")
def restore_snapshot(undo_id: str) -> Dict[str, Any]:
    """Restore a previously snapshotted undo point by ID."""
    result = restore_undo(undo_id)
    if not result.get("success"):
        raise HTTPException(
            status_code=400,
            detail=result.get("error") or f"Failed to restore undo point {undo_id}",
        )
    return {
        "status": "ok",
        "undo_id": undo_id,
        "restored_paths": result.get("restored_paths", []),
    }
