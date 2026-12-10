"""Importers for supported conversation export formats."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

from backend.memory.models import Conversation
from backend.memory.importers.chatgpt import parse_chatgpt_export
from backend.memory.importers.claude import parse_claude_export
from backend.memory.importers.text import parse_text_file


def parse_path(path: Path, import_format: Optional[str] = None) -> List[Conversation]:
    """Parse one supported export file into canonical conversations."""
    path = Path(path)
    selected_format = (import_format or "").lower()
    if path.suffix.lower() in {".md", ".markdown", ".txt"}:
        if selected_format not in {"", "markdown", "text"}:
            raise ValueError(f"{path.name} is not a {selected_format} export.")
        return [parse_text_file(path)]
    if path.suffix.lower() != ".json":
        raise ValueError(f"Unsupported conversation export: {path.name}")

    data = json.loads(path.read_text(encoding="utf-8"))
    if selected_format == "chatgpt":
        return parse_chatgpt_export(data)
    if selected_format == "claude":
        return parse_claude_export(data)
    if selected_format:
        raise ValueError(f"Unsupported import format: {selected_format}")

    conversations = data.get("conversations") if isinstance(data, dict) else data
    if not isinstance(conversations, list):
        raise ValueError("JSON export must contain a conversations array.")
    if any(isinstance(item, dict) and "mapping" in item for item in conversations):
        return parse_chatgpt_export(conversations)
    if any(
        isinstance(item, dict)
        and ("chat_messages" in item or "messages" in item)
        for item in conversations
    ):
        return parse_claude_export(conversations)
    if not conversations:
        return []
    raise ValueError(
        "Could not identify the JSON export format; pass --format chatgpt or claude."
    )


def parse_input_path(
    path: Path,
    import_format: Optional[str] = None,
) -> List[Conversation]:
    """Parse a file or recursively parse supported files in a directory."""
    path = Path(path)
    if path.is_file():
        return parse_path(path, import_format)
    if not path.is_dir():
        raise FileNotFoundError(f"Import path does not exist: {path}")
    files = sorted(
        file
        for file in path.rglob("*")
        if file.is_file()
        and not any(part.startswith(".") for part in file.relative_to(path).parts)
        and file.suffix.lower() in {".json", ".md", ".markdown", ".txt"}
    )
    conversations = []
    for file in files:
        conversations.extend(parse_path(file, import_format))
    return conversations
