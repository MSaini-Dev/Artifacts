"""Markdown-backed memory notes for an Obsidian vault."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from backend.memory.models import FACT_CATEGORIES, Fact
from backend.memory.safety import contains_sensitive_personal_data

logger = logging.getLogger(__name__)

FOLDER_BY_CATEGORY = {
    "project": "Projects",
    "preference": "Preferences",
    "skill": "Skills",
    "decision": "Decisions",
    "experience": "Experiences",
}
_CURRENT_SECTION = re.compile(
    r"(?ms)^## Current fact\s*\n(.*?)(?=^## |\Z)"
)
_SUPERSEDED_SECTION = re.compile(
    r"(?ms)^## Superseded facts\s*\n(.*?)(?=\Z)"
)


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    if not slug:
        slug = hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]
    return slug[:72]


def _yaml_value(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _read_frontmatter(text: str) -> Tuple[Dict[str, object], str]:
    if not text.startswith("---\n"):
        return {}, text
    _, _, remainder = text.partition("---\n")
    raw, separator, body = remainder.partition("\n---\n")
    if not separator:
        return {}, text
    metadata = {}
    for line in raw.splitlines():
        key, separator, value = line.partition(":")
        if not separator:
            continue
        try:
            metadata[key.strip()] = json.loads(value.strip())
        except json.JSONDecodeError:
            metadata[key.strip()] = value.strip().strip('"')
    return metadata, body


def _section_content(body: str, matcher: re.Pattern) -> str:
    match = matcher.search(body)
    return match.group(1).strip() if match else ""


class ObsidianVault:
    """Write generated notes under one isolated folder inside the user's vault."""

    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        for folder in FOLDER_BY_CATEGORY.values():
            (self.root / folder).mkdir(exist_ok=True)
        (self.root / "Review").mkdir(exist_ok=True)
        self.index_path = self.root / "index.md"
        self.log_path = self.root / "log.md"
        self.index_path.touch(exist_ok=True)
        self.log_path.touch(exist_ok=True)

    def _fact_path(self, fact: Fact) -> Path:
        folder = FOLDER_BY_CATEGORY.get(fact.category)
        if folder is None:
            raise ValueError(f"Unsupported memory category: {fact.category}")
        return self.root / folder / f"{_slug(fact.title)}.md"

    def _render_note(
        self,
        fact: Fact,
        *,
        status: str,
        previous: Optional[str] = None,
    ) -> str:
        fact_key = hashlib.sha256(
            f"{fact.category}\0{fact.title.casefold()}".encode("utf-8")
        ).hexdigest()
        content_hash = hashlib.sha256(fact.content.encode("utf-8")).hexdigest()
        metadata = {
            "type": "arya-memory",
            "status": status,
            "category": fact.category,
            "title": fact.title,
            "source_conversation": fact.source_conversation,
            "source_date": fact.source_date,
            "confidence": fact.confidence,
            "fact_key": fact_key,
            "content_hash": content_hash,
            "related": fact.related,
            "updated": datetime.now(timezone.utc).isoformat(),
        }
        frontmatter = "\n".join(
            f"{key}: {_yaml_value(value)}"
            for key, value in metadata.items()
        )
        lines = [
            "---",
            frontmatter,
            "---",
            "",
            f"# {fact.title}",
            "",
            "## Current fact",
            "",
            fact.content,
            "",
        ]
        if fact.related:
            lines.extend(["## Related", ""])
            lines.extend(f"- [[{_slug(item)}]]" for item in fact.related)
            lines.append("")
        if previous:
            lines.extend(["## Superseded facts", "", previous.strip(), ""])
        return "\n".join(lines)

    def _append_log(self, action: str, fact: Fact) -> None:
        timestamp = datetime.now(timezone.utc).isoformat()
        with self.log_path.open("a", encoding="utf-8") as log_file:
            log_file.write(
                f"- {timestamp}: {action} **{fact.title}** "
                f"({fact.category}; source `{fact.source_conversation}`).\n"
            )

    def refresh_index(self) -> None:
        entries = []
        for category, folder in FOLDER_BY_CATEGORY.items():
            notes = sorted((self.root / folder).glob("*.md"))
            for path in notes:
                metadata, _ = _read_frontmatter(path.read_text(encoding="utf-8"))
                if metadata.get("status") == "active":
                    title = str(metadata.get("title") or path.stem)
                    entries.append(
                        f"- **{category.title()}**: [[{folder}/{path.stem}|{title}]]"
                    )
        lines = ["# Arya Memory Index", "", *entries, ""]
        self.index_path.write_text("\n".join(lines), encoding="utf-8")

    @staticmethod
    def _validate_fact(fact: Fact) -> None:
        if fact.category not in FACT_CATEGORIES:
            raise ValueError(f"Unsupported memory category: {fact.category}")
        if not fact.title.strip() or not fact.content.strip():
            raise ValueError("Memory facts require a title and content.")
        if not 0.0 <= fact.confidence <= 1.0:
            raise ValueError("Memory fact confidence must be between 0 and 1.")
        if contains_sensitive_personal_data(f"{fact.title}\n{fact.content}"):
            raise ValueError("Sensitive personal data cannot be written to memory.")

    def write_fact(self, fact: Fact) -> Tuple[str, Path]:
        self._validate_fact(fact)
        path = self._fact_path(fact)
        previous = ""
        if path.exists():
            _, body = _read_frontmatter(path.read_text(encoding="utf-8"))
            current = _section_content(body, _CURRENT_SECTION)
            if current.casefold().strip() == fact.content.casefold().strip():
                return "unchanged", path
            previous = _section_content(body, _SUPERSEDED_SECTION)
            if current:
                superseded = (
                    f"- {current.replace(chr(10), ' ')} "
                    f"(superseded {datetime.now(timezone.utc).date().isoformat()})"
                )
                previous = "\n".join(part for part in (previous, superseded) if part)

        action = "superseded" if previous else "created"
        path.write_text(
            self._render_note(fact, status="active", previous=previous),
            encoding="utf-8",
        )
        self.refresh_index()
        self._append_log(action, fact)
        return action, path

    def queue_review(self, fact: Fact) -> Path:
        self._validate_fact(fact)
        digest = hashlib.sha256(
            f"{fact.category}\0{fact.title}\0{fact.content}".encode("utf-8")
        ).hexdigest()[:12]
        path = self.root / "Review" / f"{_slug(fact.title)}-{digest}.md"
        if not path.exists():
            path.write_text(self._render_note(fact, status="pending"), encoding="utf-8")
        return path

    def list_review(self) -> List[Dict[str, object]]:
        pending = []
        for path in sorted((self.root / "Review").glob("*.md")):
            metadata, body = _read_frontmatter(path.read_text(encoding="utf-8"))
            if metadata.get("status") != "pending":
                continue
            pending.append({
                "id": path.stem,
                "path": path,
                "title": metadata.get("title", path.stem),
                "category": metadata.get("category", ""),
                "confidence": metadata.get("confidence", 0.0),
                "content": _section_content(body, _CURRENT_SECTION),
            })
        return pending

    def _pending_review_path(self, note_id: str) -> Path:
        candidate = (self.root / "Review" / f"{Path(note_id).name}.md").resolve()
        if candidate.parent != (self.root / "Review").resolve() or not candidate.is_file():
            raise FileNotFoundError(f"Pending review note not found: {note_id}")
        return candidate

    def approve_review(self, note_id: str) -> Tuple[str, Path]:
        review_path = self._pending_review_path(note_id)
        metadata, body = _read_frontmatter(review_path.read_text(encoding="utf-8"))
        if metadata.get("status") != "pending":
            raise ValueError(f"Review note is not pending: {note_id}")
        content = _section_content(body, _CURRENT_SECTION)
        fact = Fact(
            category=str(metadata.get("category", "")),
            title=str(metadata.get("title", "")),
            content=content,
            source_conversation=str(metadata.get("source_conversation", "")),
            source_date=metadata.get("source_date"),
            confidence=float(metadata.get("confidence", 0.0)),
            related=list(metadata.get("related") or []),
        )
        result = self.write_fact(fact)
        review_path.unlink()
        return result

    def reject_review(self, note_id: str) -> Path:
        review_path = self._pending_review_path(note_id)
        metadata, body = _read_frontmatter(review_path.read_text(encoding="utf-8"))
        if metadata.get("status") != "pending":
            raise ValueError(f"Review note is not pending: {note_id}")
        metadata["status"] = "rejected"
        frontmatter = "\n".join(
            f"{key}: {_yaml_value(value)}"
            for key, value in metadata.items()
        )
        review_path.write_text(
            f"---\n{frontmatter}\n---\n{body}",
            encoding="utf-8",
        )
        return review_path

    def read_note(self, relative_path: str) -> str:
        candidate = (self.root / relative_path).resolve()
        if self.root != candidate and self.root not in candidate.parents:
            raise ValueError("Note path must stay inside the Arya memory folder.")
        if not candidate.is_file() or candidate.suffix.lower() != ".md":
            raise FileNotFoundError(f"Memory note not found: {relative_path}")
        return candidate.read_text(encoding="utf-8")
