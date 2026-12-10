"""Rebuildable SQLite FTS5 and embedding index for Markdown memory notes."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from backend.agent.embeddings import cosine, embed, embed_batch
from backend.memory.vault import FOLDER_BY_CATEGORY, _read_frontmatter

logger = logging.getLogger(__name__)
_CURRENT_FACT = re.compile(r"(?ms)^## Current fact\s*\n(.*?)(?=^## |\Z)")


@dataclass(frozen=True)
class MemoryHit:
    title: str
    content: str
    path: str
    score: float
    metadata: Dict[str, object]


class MemoryIndex:
    """Keep a derived, rebuildable search index over active fact notes."""

    def __init__(self, vault_root: Path, database_path: Optional[Path] = None):
        self.vault_root = Path(vault_root).expanduser().resolve()
        self.database_path = Path(database_path or self.vault_root / ".arya-memory.sqlite3")
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS memory_docs (
                    path TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    embedding TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS imported_conversations (
                    content_hash TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    source_label TEXT NOT NULL,
                    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            connection.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts
                USING fts5(path UNINDEXED, title, content)
            """)

    def _remove_doc(self, connection: sqlite3.Connection, relative_path: str) -> None:
        connection.execute("DELETE FROM memory_fts WHERE path = ?", (relative_path,))
        connection.execute("DELETE FROM memory_docs WHERE path = ?", (relative_path,))

    def reindex(self, *, rebuild: bool = False) -> int:
        """Index changed Markdown notes; with rebuild=True, recreate all derived rows."""
        files = []
        for folder in FOLDER_BY_CATEGORY.values():
            directory = self.vault_root / folder
            if directory.exists():
                files.extend(sorted(directory.glob("*.md")))
        current_paths = {path.relative_to(self.vault_root).as_posix() for path in files}
        changed = []
        with self._connect() as connection:
            if rebuild:
                connection.execute("DELETE FROM memory_fts")
                connection.execute("DELETE FROM memory_docs")
            existing = {
                row["path"]: row["content_hash"]
                for row in connection.execute("SELECT path, content_hash FROM memory_docs")
            }
            for path in files:
                relative_path = path.relative_to(self.vault_root).as_posix()
                text = path.read_text(encoding="utf-8")
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                if not rebuild and existing.get(relative_path) == digest:
                    continue
                metadata, body = _read_frontmatter(text)
                match = _CURRENT_FACT.search(body)
                content = match.group(1).strip() if match else ""
                if metadata.get("status") != "active" or not content:
                    self._remove_doc(connection, relative_path)
                    continue
                title = str(metadata.get("title") or path.stem)
                changed.append((
                    relative_path,
                    title,
                    content,
                    json.dumps(metadata, ensure_ascii=False),
                    digest,
                ))

            present = set(existing) | current_paths
            for stale_path in present - current_paths:
                self._remove_doc(connection, stale_path)

            if not changed:
                return 0

            vectors = embed_batch([f"{title}\n{content}" for _, title, content, _, _ in changed])
            for row, vector in zip(changed, vectors):
                relative_path, title, content, metadata, digest = row
                self._remove_doc(connection, relative_path)
                connection.execute(
                    """
                    INSERT INTO memory_docs(path, title, content, metadata, content_hash, embedding)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        relative_path,
                        title,
                        content,
                        metadata,
                        digest,
                        json.dumps(vector),
                    ),
                )
                connection.execute(
                    "INSERT INTO memory_fts(path, title, content) VALUES (?, ?, ?)",
                    (relative_path, title, content),
                )
        return len(changed)

    def was_imported(self, content_hash: str) -> bool:
        with self._connect() as connection:
            return connection.execute(
                "SELECT 1 FROM imported_conversations WHERE content_hash = ?",
                (content_hash,),
            ).fetchone() is not None

    def record_import(self, content_hash: str, source_id: str, source_label: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO imported_conversations(content_hash, source_id, source_label)
                VALUES (?, ?, ?)
                """,
                (content_hash, source_id, source_label),
            )

    def search(
        self,
        query: str,
        *,
        threshold: float = 0.22,
        max_results: int = 8,
        token_budget: int = 600,
    ) -> List[MemoryHit]:
        """Return concise, provenance-bearing memory hits under a token budget."""
        if not query.strip():
            return []
        self.reindex()
        terms = re.findall(r"[\w-]+", query, flags=re.UNICODE)
        fts_query = " OR ".join(f'"{term.replace(chr(34), "")}"' for term in terms)
        lexical_rank = {}
        if fts_query:
            with self._connect() as connection:
                rows = connection.execute(
                    """
                    SELECT path FROM memory_fts
                    WHERE memory_fts MATCH ?
                    ORDER BY bm25(memory_fts)
                    """,
                    (fts_query,),
                ).fetchall()
            lexical_rank = {
                row["path"]: 1.0 / (rank + 1)
                for rank, row in enumerate(rows)
            }

        query_vector = embed(query)
        with self._connect() as connection:
            documents = connection.execute(
                "SELECT path, title, content, metadata, embedding FROM memory_docs"
            ).fetchall()

        scored = []
        for row in documents:
            stored_vector = json.loads(row["embedding"])
            semantic = max(0.0, cosine(query_vector, stored_vector))
            lexical = lexical_rank.get(row["path"], 0.0)
            score = 0.6 * semantic + 0.4 * lexical
            if score < threshold:
                continue
            scored.append((
                score,
                row["path"],
                row["title"],
                row["content"],
                json.loads(row["metadata"]),
            ))
        scored.sort(key=lambda item: item[0], reverse=True)

        hits = []
        used_tokens = 0
        for score, path, title, content, metadata in scored:
            rendered = f"{title}: {content}"
            token_count = max(1, (len(rendered) + 3) // 4)
            if used_tokens + token_count > token_budget:
                remaining = token_budget - used_tokens
                if remaining <= 8:
                    break
                rendered = rendered[:remaining * 4]
                content = rendered[len(title) + 2:] if rendered.startswith(f"{title}: ") else rendered
                token_count = remaining
            hits.append(MemoryHit(
                title=title,
                content=content,
                path=path,
                score=round(score, 4),
                metadata=metadata,
            ))
            used_tokens += token_count
            if len(hits) >= max_results:
                break
        return hits
