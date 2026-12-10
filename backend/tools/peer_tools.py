"""
Peer Communication Tools for Arya Multi-Agent System.

Provides `ask_agent`, enabling a specialist agent to query or delegate sub-tasks
to a peer specialist with cycle detection and depth limiting.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Execution context tracking active call stack per thread
_active_peer_stack: list[str] = []
MAX_PEER_DEPTH = 2


def ask_agent(agent_name: str, question: str) -> Dict[str, Any]:
    """
    Ask a peer specialist agent for assistance or information.

    Args:
        agent_name: ID of the specialist agent to ask (e.g. 'machine', 'web_researcher', 'google_cloud', 'browser', 'self_update').
        question: Specific, self-contained question or task for the peer.
    """
    target = str(agent_name).strip().lower()

    # 1. Circular call check & depth limit
    if target in _active_peer_stack:
        return {
            "status": "failed",
            "error": f"Circular peer delegation detected: '{target}' is already in call stack: {_active_peer_stack}",
        }

    if len(_active_peer_stack) >= MAX_PEER_DEPTH:
        return {
            "status": "failed",
            "error": f"Maximum peer delegation depth ({MAX_PEER_DEPTH}) reached. Cannot ask '{target}'.",
        }

    from backend.agent.agent_profiles import get_agent_profile
    profile = get_agent_profile(target)
    if not profile or target == "assistant":
        return {
            "status": "failed",
            "error": f"Agent '{target}' does not exist or cannot be called as a specialist.",
        }

    from backend.agent.orchestrator import _get_specialist_tools, _publish_orchestration_event, _run_specialist

    caller = _active_peer_stack[-1] if _active_peer_stack else "unknown"
    _publish_orchestration_event(
        "peer_call",
        "started",
        sender=caller,
        recipient=target,
        question=question[:200],
    )

    _active_peer_stack.append(target)
    try:
        tools, _ = _get_specialist_tools(target, question)
        result = _run_specialist(
            agent_id=target,
            request=question,
            tools=tools,
            max_turns=6,
            verbose=False,
        )
        _publish_orchestration_event(
            "peer_call",
            "completed" if result.get("status") in ("done", "completed", "success") else "failed",
            sender=caller,
            recipient=target,
            result_summary=result.get("summary", ""),
        )
        return result
    except Exception as exc:
        _publish_orchestration_event(
            "peer_call",
            "failed",
            sender=caller,
            recipient=target,
            error=str(exc),
        )
        return {"status": "failed", "error": f"Error calling peer agent '{target}': {exc}"}
    finally:
        if _active_peer_stack and _active_peer_stack[-1] == target:
            _active_peer_stack.pop()
