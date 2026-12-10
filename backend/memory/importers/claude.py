"""Parser for Claude conversation exports."""

from __future__ import annotations

from typing import Any, Dict, List

from backend.memory.importers.chatgpt import _text_from_content, _timestamp
from backend.memory.models import Conversation, Message


def _conversation_items(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, dict):
        data = data.get("conversations")
    if not isinstance(data, list):
        raise ValueError("Claude export must be an array of conversations.")
    if not all(isinstance(item, dict) for item in data):
        raise ValueError("Claude export contains a malformed conversation.")
    return data


def parse_claude_export(data: Any) -> List[Conversation]:
    """Convert Claude's chat_messages/messages export to canonical records."""
    result = []
    for item in _conversation_items(data):
        raw_messages = item.get("chat_messages") or item.get("messages")
        if not isinstance(raw_messages, list):
            raise ValueError("Claude conversation is missing chat_messages.")
        messages = []
        for raw in raw_messages:
            if not isinstance(raw, dict):
                continue
            sender = raw.get("sender") or raw.get("role")
            role = {
                "human": "user",
                "user": "user",
                "assistant": "assistant",
                "claude": "assistant",
            }.get(str(sender).lower())
            if role is None:
                continue
            content = _text_from_content(
                raw.get("text", raw.get("content", raw.get("message")))
            )
            if content:
                messages.append(Message(
                    role,
                    content,
                    _timestamp(raw.get("created_at") or raw.get("timestamp")),
                ))
        result.append(Conversation(
            conversation_id=str(item.get("uuid") or item.get("id") or ""),
            source="claude",
            title=str(item.get("name") or item.get("title") or "Imported Claude conversation"),
            created_at=_timestamp(item.get("created_at") or item.get("createdAt")),
            messages=messages,
        ))
    return result
