"""Canonical types shared by Arya's long-term memory components."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional

FACT_CATEGORIES = {
    "project",
    "preference",
    "skill",
    "decision",
    "experience",
}


@dataclass(frozen=True)
class Message:
    role: str
    content: str
    created_at: Optional[str] = None


@dataclass(frozen=True)
class Conversation:
    conversation_id: str
    source: str
    title: str
    created_at: Optional[str]
    messages: List[Message]
    content_hash: str = field(default="")

    def __post_init__(self) -> None:
        if not self.content_hash:
            serialized = json.dumps(
                [
                    (message.role, message.content)
                    for message in self.messages
                ],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            object.__setattr__(
                self,
                "content_hash",
                hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
            )
        if not self.conversation_id:
            object.__setattr__(
                self,
                "conversation_id",
                f"conversation_{self.content_hash[:16]}",
            )

    @property
    def text(self) -> str:
        return "\n\n".join(
            f"{message.role}: {message.content}"
            for message in self.messages
            if message.content.strip()
        )


@dataclass(frozen=True)
class Fact:
    category: str
    title: str
    content: str
    source_conversation: str
    source_date: Optional[str]
    confidence: float
    related: List[str] = field(default_factory=list)
    metadata: Dict[str, str] = field(default_factory=dict)
