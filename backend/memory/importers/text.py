"""Parser for plain text and role-labeled Markdown conversations."""

from __future__ import annotations

import re
from pathlib import Path

from backend.memory.models import Conversation, Message

_ROLE_LINE = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(user|human|assistant|claude|chatgpt)\s*:\s*"
)


def parse_text_file(path: Path) -> Conversation:
    """Parse role-labeled text, or preserve an unlabeled file as one user message."""
    text = Path(path).read_text(encoding="utf-8")
    matches = list(_ROLE_LINE.finditer(text))
    messages = []
    if matches:
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            content = text[match.end():end].strip()
            role = match.group(1).lower()
            role = "user" if role in {"user", "human"} else "assistant"
            if content:
                messages.append(Message(role, content))
    elif text.strip():
        messages.append(Message("user", text.strip()))

    created_at = Path(path).stat().st_mtime
    return Conversation(
        conversation_id=Path(path).stem,
        source=Path(path).suffix.lower().lstrip(".") or "text",
        title=Path(path).stem,
        created_at=str(created_at),
        messages=messages,
    )
