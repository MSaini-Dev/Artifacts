"""
Compatibility shim.

The old sequential planner → specialist → verifier flow is replaced by the
embedding-based orchestration described in the ARYA Orchestration Flow HTML.

This module now simply forwards to the new orchestrator so existing callers
continue to work.
"""

from backend.agent.orchestrator import call_orchestrator


def call_multi_agent(user_prompt: str, verbose: bool = True) -> str:
    """Deprecated name – routes to the new orchestrator."""
    return call_orchestrator(user_prompt, verbose=verbose)
