"""Memory lifecycle, import deduplication, and retrieval provider."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.agent.brain_langchain.brain_types import MemoryItem
from backend.memory.extractor import CONFIDENCE_THRESHOLD, FactExtractor
from backend.memory.importers import parse_input_path
from backend.memory.index import MemoryIndex
from backend.memory.models import Conversation, Message
from backend.memory.vault import ObsidianVault

logger = logging.getLogger(__name__)
MEMORY_DATA_ROOT = Path(__file__).resolve().parents[2] / "data"
DEFAULT_OBSIDIAN_VAULT = MEMORY_DATA_ROOT / "AryaMemory_Primary"


class MemoryProvider:
    """Orchestrate source import, extraction, Obsidian writes, and recall."""

    def __init__(
        self,
        vault_path: Path,
        *,
        confidence_threshold: float = CONFIDENCE_THRESHOLD,
        database_path: Optional[Path] = None,
    ):
        self.obsidian_root = Path(vault_path).expanduser().resolve()
        self.memory_root = self.obsidian_root / "AryaMemory"
        self.vault = ObsidianVault(self.memory_root)
        self.index = MemoryIndex(self.memory_root, database_path)
        self.extractor = FactExtractor(confidence_threshold)

    def prefetch(self, query: str, *, token_budget: int = 480) -> List[MemoryItem]:
        hits = self.index.search(query, token_budget=token_budget)
        return [
            MemoryItem(
                content=hit.content,
                metadata={
                    "source": hit.title,
                    "path": hit.path,
                    "confidence": hit.metadata.get("confidence"),
                    "score": hit.score,
                },
            )
            for hit in hits
        ]

    def _process_conversation(
        self,
        conversation: Conversation,
        source_label: str,
    ) -> Dict[str, int]:
        if self.index.was_imported(conversation.content_hash):
            return {"skipped": 1, "saved": 0, "review": 0, "blocked": 0}

        result = self.extractor.extract(conversation)
        counts = {"skipped": 0, "saved": 0, "review": 0, "blocked": 0}
        if result.blocked_reason:
            counts["blocked"] = 1
            logger.info(
                "Memory extraction skipped conversation %s (%s).",
                conversation.conversation_id,
                result.blocked_reason,
            )
        for fact in result.facts:
            if self.extractor.is_high_confidence(fact):
                self.vault.write_fact(fact)
                counts["saved"] += 1
            else:
                self.vault.queue_review(fact)
                counts["review"] += 1
        self.index.record_import(
            conversation.content_hash,
            conversation.conversation_id,
            Path(source_label).name,
        )
        return counts

    def import_path(
        self,
        path: Path,
        *,
        import_format: Optional[str] = None,
    ) -> Dict[str, int]:
        conversations = parse_input_path(path, import_format)
        totals = {"conversations": len(conversations), "skipped": 0, "saved": 0, "review": 0, "blocked": 0}
        for conversation in conversations:
            counts = self._process_conversation(conversation, Path(path).name)
            for key, value in counts.items():
                totals[key] += value
        self.index.reindex()
        return totals

    def sync_turn(self, turn: Dict[str, Any]) -> Dict[str, int]:
        """Extract durable facts from one completed Arya user/assistant turn."""
        user_text = turn.get("user_prompt")
        assistant_text = turn.get("assistant_answer")
        if not isinstance(user_text, str) or not isinstance(assistant_text, str):
            raise ValueError("A synced turn requires user_prompt and assistant_answer strings.")
        conversation = Conversation(
            conversation_id=str(turn.get("conversation_id") or turn.get("turn_id") or ""),
            source="arya",
            title="Arya completed turn",
            created_at=turn.get("created_at"),
            messages=[
                # The importer retains the user request and the verified final response only.
                Message("user", user_text),
                Message("assistant", assistant_text),
            ],
        )
        counts = self._process_conversation(conversation, "arya")
        self.index.reindex()
        return counts

    def search(self, query: str, *, token_budget: int = 600) -> List[Dict[str, Any]]:
        return [
            {
                "title": hit.title,
                "content": hit.content,
                "path": hit.path,
                "score": hit.score,
                "metadata": hit.metadata,
            }
            for hit in self.index.search(query, token_budget=token_budget)
        ]

    def consolidate(self) -> int:
        self.vault.refresh_index()
        return self.index.reindex(rebuild=True)


_provider: Optional[MemoryProvider] = None


def get_memory_provider() -> MemoryProvider:
    """Return the configured vault provider, defaulting to the primary vault."""
    global _provider
    configured_path = Path(
        os.environ.get("ARYA_MEMORY_VAULT_PATH", str(DEFAULT_OBSIDIAN_VAULT))
    )
    if _provider is None or _provider.obsidian_root != configured_path.expanduser().resolve():
        _provider = MemoryProvider(configured_path)
    return _provider


def reset_memory_provider() -> None:
    """Reset the cached provider; intended for tests and configuration reloads."""
    global _provider
    _provider = None
