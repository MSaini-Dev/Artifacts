"""Optional stdio MCP server for sharing Arya's approved memory."""

from __future__ import annotations

from typing import List, Optional

from backend.memory.models import Fact
from backend.memory.provider import MemoryProvider, get_memory_provider


def create_server(provider: Optional[MemoryProvider] = None):
    try:
        from fastmcp import FastMCP
    except ImportError as exc:
        raise RuntimeError(
            "The optional MCP server requires FastMCP; install "
            "backend/memory/requirements-mcp.txt."
        ) from exc

    memory = provider or get_memory_provider()
    server = FastMCP("Arya Memory")

    @server.tool()
    def search_memory(query: str, token_budget: int = 600) -> List[dict]:
        """Search relevant saved memory and return concise source-linked facts."""
        return memory.search(query, token_budget=token_budget)

    @server.tool()
    def read_note(relative_path: str) -> str:
        """Read a Markdown note within the AryaMemory folder."""
        return memory.vault.read_note(relative_path)

    @server.tool()
    def add_fact(
        category: str,
        title: str,
        content: str,
        source_conversation: str = "mcp",
        source_date: Optional[str] = None,
        confidence: float = 1.0,
        related: Optional[List[str]] = None,
    ) -> dict:
        """Add a non-sensitive memory fact, queuing low-confidence facts for review."""
        fact = Fact(
            category=category,
            title=title,
            content=content,
            source_conversation=source_conversation,
            source_date=source_date,
            confidence=confidence,
            related=related or [],
        )
        if memory.extractor.is_high_confidence(fact):
            status, path = memory.vault.write_fact(fact)
        else:
            path = memory.vault.queue_review(fact)
            status = "review"
        memory.index.reindex()
        return {
            "status": status,
            "path": path.relative_to(memory.memory_root).as_posix(),
        }

    return server


def main() -> None:
    create_server().run()


if __name__ == "__main__":
    main()
