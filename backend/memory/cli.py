"""Command-line tools for Arya's Obsidian memory vault."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional, Sequence

from backend.memory.extractor import FactExtractor
from backend.memory.importers import parse_input_path
from backend.memory.provider import get_memory_provider


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage Arya's long-term memory.")
    commands = parser.add_subparsers(dest="command", required=True)

    import_command = commands.add_parser("import", help="Import a conversation export.")
    import_command.add_argument("path", type=Path)
    import_command.add_argument("--format", choices=("chatgpt", "claude", "markdown", "text"))

    commands.add_parser("reindex", help="Rebuild the search index from Markdown notes.")

    search_command = commands.add_parser("search", help="Search saved memory.")
    search_command.add_argument("query")
    search_command.add_argument("--token-budget", type=int, default=600)

    review_command = commands.add_parser("review", help="List or resolve low-confidence facts.")
    group = review_command.add_mutually_exclusive_group()
    group.add_argument("--approve")
    group.add_argument("--reject")
    extract_command = commands.add_parser(
        "extract-check",
        help="Extract live-LLM facts from sample conversations for inspection.",
    )
    extract_command.add_argument(
        "--path",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "tests"
        / "data"
        / "chatgpt_five_conversations.json",
    )
    extract_command.add_argument("--limit", type=int, default=5)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    provider = get_memory_provider()

    if args.command == "import":
        result = provider.import_path(args.path, import_format=args.format)
        print(json.dumps(result, indent=2))
        return 0

    if args.command == "reindex":
        count = provider.consolidate()
        print(f"Indexed {count} changed memory note(s).")
        return 0

    if args.command == "search":
        print(json.dumps(
            provider.search(args.query, token_budget=args.token_budget),
            ensure_ascii=False,
            indent=2,
        ))
        return 0

    if args.command == "review":
        if args.approve:
            action, path = provider.vault.approve_review(args.approve)
            provider.index.reindex()
            print(f"{action}: {path.relative_to(provider.memory_root)}")
            return 0
        if args.reject:
            path = provider.vault.reject_review(args.reject)
            print(f"rejected: {path.relative_to(provider.memory_root)}")
            return 0
        pending = provider.vault.list_review()
        for item in pending:
            print(
                f"{item['id']} | {item['category']} | "
                f"confidence={item['confidence']} | {item['title']}\n"
                f"  {item['content']}"
            )
        print(f"{len(pending)} item(s) awaiting review.")
        return 0

    if args.command == "extract-check":
        conversations = parse_input_path(args.path, "chatgpt")[: max(0, args.limit)]
        extractor = FactExtractor()
        report = []
        for conversation in conversations:
            try:
                result = extractor.extract(conversation)
                report.append({
                    "conversation_id": conversation.conversation_id,
                    "title": conversation.title,
                    "blocked_reason": result.blocked_reason,
                    "facts": [
                        {
                            "category": fact.category,
                            "title": fact.title,
                            "content": fact.content,
                            "confidence": fact.confidence,
                            "source_conversation": fact.source_conversation,
                            "source_date": fact.source_date,
                        }
                        for fact in result.facts
                    ],
                })
            except Exception as exc:
                report.append({
                    "conversation_id": conversation.conversation_id,
                    "title": conversation.title,
                    "error": str(exc),
                    "facts": [],
                })
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    raise ValueError(f"Unknown memory command: {args.command}")
