"""Token-budgeted conversation packing shared by Arya model-call paths."""

from __future__ import annotations

import json
import logging
import math
import os
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

logger = logging.getLogger(__name__)

DEFAULT_CONTEXT_WINDOW_TOKENS = 32768
DEFAULT_OUTPUT_RESERVE_TOKENS = 4096
COMPACTION_TRIGGER = 0.75
COMPACTION_TARGET = 0.40
MAX_TOOL_RESULT_CHARS = 4000
MAX_SUMMARY_SOURCE_CHARS = 3000


def _configured_context_window() -> int:
    configured = os.environ.get("ARYA_CONTEXT_WINDOW_TOKENS")
    configured_limit: Optional[int] = None
    if configured:
        try:
            configured_limit = int(configured)
        except ValueError as exc:
            raise ValueError("ARYA_CONTEXT_WINDOW_TOKENS must be a positive integer.") from exc
        if configured_limit < 1:
            raise ValueError("ARYA_CONTEXT_WINDOW_TOKENS must be a positive integer.")

    try:
        from backend.agent.brain_langchain.api_manager.db_updater import get_connection

        with get_connection() as conn:
            row = conn.execute(
                """
                SELECT MIN(context_window) AS context_window
                FROM models
                WHERE status = 'active' AND context_window > 0
                """
            ).fetchone()
        if row and row["context_window"]:
            database_limit = int(row["context_window"])
            return min(configured_limit, database_limit) if configured_limit else database_limit
    except Exception:
        logger.exception("Could not read configured model context-window limits.")

    if configured_limit:
        logger.info("Using ARYA_CONTEXT_WINDOW_TOKENS=%s for context budgeting.", configured_limit)
        return configured_limit

    logger.warning(
        "No active model context-window limit is configured; using %s tokens. "
        "Set ARYA_CONTEXT_WINDOW_TOKENS or configure model limits for accurate budgeting.",
        DEFAULT_CONTEXT_WINDOW_TOKENS,
    )
    return DEFAULT_CONTEXT_WINDOW_TOKENS


def _role(message: Any) -> str:
    if isinstance(message, dict):
        return str(message.get("role") or "")
    if isinstance(message, HumanMessage):
        return "user"
    if isinstance(message, AIMessage):
        return "assistant"
    if isinstance(message, ToolMessage):
        return "tool"
    if isinstance(message, SystemMessage):
        return "system"
    return str(getattr(message, "type", ""))


def _content(message: Any) -> str:
    if isinstance(message, dict):
        value = message.get("content")
    else:
        value = getattr(message, "content", "")
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _tool_calls(message: Any) -> List[Any]:
    if isinstance(message, dict):
        return list(message.get("tool_calls") or [])
    return list(getattr(message, "tool_calls", []) or [])


def _tool_schema(tool: Any) -> Any:
    if isinstance(tool, dict):
        return tool
    schema = getattr(tool, "args_schema", None)
    if hasattr(schema, "model_json_schema"):
        parameters = schema.model_json_schema()
    elif hasattr(schema, "schema"):
        parameters = schema.schema()
    else:
        parameters = getattr(tool, "args", {})
    return {
        "name": getattr(tool, "name", type(tool).__name__),
        "description": getattr(tool, "description", ""),
        "parameters": parameters,
    }


def _estimate_tokens(messages: Sequence[Any], tools: Optional[Sequence[Any]] = None) -> int:
    serialized = {
        "messages": [
            {
                "role": _role(message),
                "content": _content(message),
                "tool_calls": _tool_calls(message),
                "tool_call_id": getattr(message, "tool_call_id", None),
            }
            for message in messages
        ],
        "tools": [_tool_schema(tool) for tool in (tools or [])],
    }
    encoded = json.dumps(serialized, ensure_ascii=False, default=str, separators=(",", ":"))
    return math.ceil(len(encoded.encode("utf-8")) / 3) + 4 * len(messages)


def _replace_content(message: Any, content: str) -> Any:
    if isinstance(message, dict):
        copied = dict(message)
        copied["content"] = content
        return copied
    if hasattr(message, "model_copy"):
        return message.model_copy(update={"content": content})
    return message.copy(update={"content": content})


def _group_turns(messages: Sequence[Any]) -> List[List[Any]]:
    turns: List[List[Any]] = []
    current: List[Any] = []
    index = 0
    while index < len(messages):
        message = messages[index]
        role = _role(message)
        if role == "user" and current:
            turns.append(current)
            current = []
        elif role == "assistant" and _tool_calls(message) and current:
            turns.append(current)
            current = []

        current.append(message)
        index += 1
        if role == "assistant" and _tool_calls(message):
            while index < len(messages) and _role(messages[index]) == "tool":
                current.append(messages[index])
                index += 1
            turns.append(current)
            current = []

    if current:
        turns.append(current)
    return turns


class ContextManager:
    """Compacts a run's request history when it approaches its context budget."""

    def __init__(
        self,
        model: Any,
        *,
        context_window_tokens: Optional[int] = None,
        output_reserve_tokens: Optional[int] = None,
    ) -> None:
        self.model = model
        if context_window_tokens is not None and context_window_tokens < 1:
            raise ValueError("context_window_tokens must be a positive integer.")
        if output_reserve_tokens is not None and output_reserve_tokens < 0:
            raise ValueError("output_reserve_tokens must not be negative.")
        self.context_window_tokens = (
            context_window_tokens
            if context_window_tokens is not None
            else _configured_context_window()
        )
        model_max_tokens = getattr(model, "max_tokens", None)
        self.output_reserve_tokens = (
            output_reserve_tokens
            if output_reserve_tokens is not None
            else int(model_max_tokens or DEFAULT_OUTPUT_RESERVE_TOKENS)
        )
        self.last_usage: Dict[str, int] = {}
        self._last_request_estimate: Optional[int] = None
        self.archived_context: Dict[str, Any] = {}

    def record_usage(self, response: Any) -> None:
        """Retain provider usage so the next estimate starts from measured tokens."""
        additional = getattr(response, "additional_kwargs", {}) or {}
        usage = additional.get("usage")
        if not isinstance(usage, dict):
            return
        self.last_usage = {
            key: value
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if isinstance((value := usage.get(key)), int) and not isinstance(value, bool) and value >= 0
        }

    def _projected_tokens(self, messages: Sequence[Any], tools: Optional[Sequence[Any]]) -> int:
        estimate = _estimate_tokens(messages, tools)
        measured_prompt = self.last_usage.get("prompt_tokens")
        if measured_prompt is not None and self._last_request_estimate is not None:
            estimate = max(
                estimate,
                measured_prompt + max(0, estimate - self._last_request_estimate),
            )
        return estimate + self.output_reserve_tokens

    def prepare(
        self,
        messages: Sequence[Any],
        tools: Optional[Sequence[Any]] = None,
    ) -> List[Any]:
        """Return a budgeted request while leaving caller-owned messages untouched."""
        original = list(messages)
        projected = self._projected_tokens(original, tools)
        if projected <= self.context_window_tokens * COMPACTION_TRIGGER:
            self._last_request_estimate = _estimate_tokens(original, tools)
            return original

        packed = self._cap_tool_results(original)
        compacted = packed
        if self._projected_tokens(packed, tools) > self.context_window_tokens * COMPACTION_TRIGGER:
            compacted = self._summarize_old_turns(packed, tools)
            if compacted is None:
                if self._projected_tokens(packed, tools) <= self.context_window_tokens * COMPACTION_TRIGGER:
                    self._last_request_estimate = _estimate_tokens(packed, tools)
                    return packed
                logger.warning(
                    "Context summary failed; preserving the uncompressed request history."
                )
                self._last_request_estimate = _estimate_tokens(original, tools)
                return original

        self._last_request_estimate = _estimate_tokens(compacted, tools)
        logger.info(
            "Prepared model context: %s -> %s estimated tokens (limit %s).",
            projected,
            self._projected_tokens(compacted, tools),
            self.context_window_tokens,
        )
        return compacted

    def _cap_tool_results(self, messages: Sequence[Any]) -> List[Any]:
        packed = list(messages)
        result_limit = min(
            MAX_TOOL_RESULT_CHARS,
            max(512, int(self.context_window_tokens * 0.1 * 3)),
        )
        for index, message in enumerate(packed):
            if _role(message) != "tool":
                continue
            content = _content(message)
            if len(content) <= result_limit:
                continue
            archive_id = uuid4().hex[:12]
            self.archived_context[archive_id] = message
            clipped = (
                content[:result_limit]
                + f"\n[Tool output truncated in request; full result retained in run archive {archive_id}.]"
            )
            packed[index] = _replace_content(message, clipped)
        return packed

    def _summarize_old_turns(
        self,
        messages: Sequence[Any],
        tools: Optional[Sequence[Any]],
    ) -> Optional[List[Any]]:
        first_user_index = next(
            (index for index, message in enumerate(messages) if _role(message) == "user"),
            None,
        )
        if first_user_index is None:
            return list(messages)

        first_user = messages[first_user_index]
        prefix = [message for message in messages if _role(message) == "system"]
        prefix.extend(
            message
            for index, message in enumerate(messages[:first_user_index])
            if _role(message) != "system"
        )
        prefix.append(first_user)
        remaining = [
            message
            for index, message in enumerate(messages)
            if index > first_user_index and _role(message) != "system"
        ]
        turns = _group_turns(remaining)
        if len(turns) < 2:
            return None

        target = self.context_window_tokens * COMPACTION_TARGET
        prefix_estimate = _estimate_tokens(prefix, tools)
        recent_budget = max(
            1,
            int(target - self.output_reserve_tokens - prefix_estimate - self.context_window_tokens * 0.1),
        )
        recent_turns: List[List[Any]] = []
        recent_estimate = 0
        for turn in reversed(turns):
            turn_estimate = _estimate_tokens(turn)
            if recent_turns and recent_estimate + turn_estimate > recent_budget:
                break
            recent_turns.insert(0, list(turn))
            recent_estimate += turn_estimate
        old_turns = turns[:len(turns) - len(recent_turns)]
        if not old_turns:
            return None

        summary = self._summarize(old_turns)
        if not summary:
            return None

        archive_id = uuid4().hex[:12]
        self.archived_context[archive_id] = old_turns
        summary_message = SystemMessage(
            content=(
                "[Earlier context summary]\n"
                f"{summary}\n"
                f"[Full earlier messages are retained in run archive {archive_id}.]"
            )
        )
        candidate = [*prefix, summary_message]
        for turn in recent_turns:
            candidate.extend(turn)
        if self._projected_tokens(candidate, tools) <= target:
            return candidate
        return None

    def _summarize(self, turns: Iterable[Sequence[Any]]) -> str:
        lines: List[str] = []
        for turn in turns:
            for message in turn:
                role = _role(message)
                content = _content(message)
                if len(content) > MAX_SUMMARY_SOURCE_CHARS:
                    content = (
                        content[:MAX_SUMMARY_SOURCE_CHARS]
                        + "\n[Excerpt; complete message retained in run archive.]"
                    )
                if content:
                    lines.append(f"{role}: {content}")
                calls = _tool_calls(message)
                if calls:
                    lines.append("Tool calls: " + json.dumps(calls, ensure_ascii=False, default=str))
        if not lines:
            return ""

        try:
            response = self.model.invoke([
                SystemMessage(
                    content=(
                        "Summarize prior task context accurately and concisely. Preserve exact IDs, "
                        "paths, decisions, verified outcomes, unresolved work, and blockers. "
                        "Do not invent facts or mark completed work as pending."
                    )
                ),
                HumanMessage(content="\n".join(lines)),
            ])
        except Exception:
            logger.exception("Could not summarize model context.")
            return ""
        return _content(response).strip()
