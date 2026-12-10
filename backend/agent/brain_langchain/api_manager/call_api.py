"""
call_api.py — SQLite DB-backed size-ranked failover across providers/models/keys.
"""

from typing import Dict, Any, Optional, List

from backend.agent.brain_langchain.api_manager.api_caller import api_caller
from backend.agent.brain_langchain.brain_types import ToolSpec, tool_specs_to_openai

def call_api(
    user_prompt: Optional[str] = None,
    system_prompt: Optional[str] = None,
    tools: Optional[List[ToolSpec]] = None,
    store: Optional[Any] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    key_name: Optional[str] = None,
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    buffer: int = 0,
    messages: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Main entry point for API calls backed by SQLite database API_Store.db.
    """
    tools_openai = tool_specs_to_openai(tools) if tools else None

    data: Dict[str, Any] = {
        "user_prompt": user_prompt,
        "system_prompt": system_prompt,
        "tools": tools_openai,
        "temperature": temperature,
        "max_tokens": max_tokens or 4096,
    }
    if messages:
        data["messages"] = messages

    result = api_caller(
        data=data,
        target_provider=provider,
        target_model=model,
        target_key_name=key_name,
    )

    return result
