"""Parser for ChatGPT conversations.json exports."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from backend.memory.models import Conversation, Message


def _timestamp(value: Any) -> Optional[str]:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    return str(value) if value else None


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, dict):
        parts = content.get("parts")
        if isinstance(parts, list):
            return "\n".join(
                part if isinstance(part, str) else str(part.get("text", ""))
                for part in parts
                if isinstance(part, (str, dict))
            ).strip()
        text = content.get("text")
        return text.strip() if isinstance(text, str) else ""
    if isinstance(content, list):
        return "\n".join(
            item if isinstance(item, str) else str(item.get("text", ""))
            for item in content
            if isinstance(item, (str, dict))
        ).strip()
    return ""


def _conversation_items(data: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(data, dict):
        data = data.get("conversations")
    if not isinstance(data, list):
        raise ValueError("ChatGPT export must be an array of conversations.")
    if not all(isinstance(item, dict) for item in data):
        raise ValueError("ChatGPT export contains a malformed conversation.")
    return data


def parse_chatgpt_export(data: Any) -> List[Conversation]:
    """Convert ChatGPT's message-mapping export structure to canonical records."""
    result = []
    for item in _conversation_items(data):
        mapping = item.get("mapping")
        if not isinstance(mapping, dict):
            raise ValueError("ChatGPT conversation is missing its mapping.")
        messages = []
        for node in mapping.values():
            if not isinstance(node, dict):
                continue
            message = node.get("message")
            if not isinstance(message, dict):
                continue
            author = message.get("author") or {}
            role = author.get("role") if isinstance(author, dict) else None
            if role not in {"user", "assistant"}:
                continue
            content = _text_from_content(message.get("content"))
            if content:
                messages.append((
                    message.get("create_time"),
                    Message(role, content, _timestamp(message.get("create_time"))),
                ))
        messages.sort(key=lambda pair: pair[0] if isinstance(pair[0], (int, float)) else 0)
        result.append(Conversation(
            conversation_id=str(item.get("conversation_id") or item.get("id") or ""),
            source="chatgpt",
            title=str(item.get("title") or "Imported ChatGPT conversation"),
            created_at=_timestamp(item.get("create_time")),
            messages=[message for _, message in messages],
        ))
    return result
