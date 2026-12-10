"""
ARYA agent package – orchestration matching the HTML architecture.

Public entry points:
  from backend.agent.orchestrator import call_orchestrator
  from backend.agent.routers import route_agents, route_tools
"""

from backend.agent.routers import route_agents, route_tools, embed, cosine

# orchestrator pulls in langchain_core; import it lazily so routers stay usable
def __getattr__(name: str):
    if name == "call_orchestrator":
        from backend.agent.orchestrator import call_orchestrator
        return call_orchestrator
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "call_orchestrator",
    "route_agents",
    "route_tools",
    "embed",
    "cosine",
]
