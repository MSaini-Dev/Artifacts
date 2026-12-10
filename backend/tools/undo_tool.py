"""
Undo restoration tool registered in the tool registry.
"""

from typing import Any, Dict
from backend.agent.permissions import restore_undo


def restore_undo_snapshot(undo_id: str) -> Dict[str, Any]:
    """Restore a previously snapshotted file or directory backup by undo ID."""
    return restore_undo(undo_id_or_path=undo_id)
