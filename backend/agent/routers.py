"""
Agent Router + Tool Router (embedding-based selection)

Matches the ARYA Orchestration Flow HTML:

- Agent Router (root of the tree)
  embeds the user query and keeps agents whose description
  cosine-similarity is >= threshold, falling back to the best two if needed.

- Tool Router
  when call_agent is invoked, embeds the *request* and keeps threshold-matched
  tools, filling a minimum count and respecting a hard maximum.
  The specialist receives an isolated context + the filtered tool set.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.agent.embeddings import cosine, embed, embed_batch


# ---------------------------------------------------------------------------
# Agent Router
# ---------------------------------------------------------------------------

def _configured_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number.") from exc


def _configured_positive_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer.") from exc
    if parsed < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return parsed


DEFAULT_AGENT_THRESHOLD = _configured_float("ARYA_AGENT_SCORE_THRESHOLD", 0.30)
DEFAULT_AGENT_FALLBACK_COUNT = 2
DEFAULT_TOOL_SCORE_THRESHOLD = _configured_float("ARYA_TOOL_SCORE_THRESHOLD", 0.20)
DEFAULT_TOOL_MINIMUM = _configured_positive_int("ARYA_TOOL_MINIMUM", 3)
TOOL_HARD_MAXIMUM = 15
DEFAULT_TOOL_MAXIMUM = TOOL_HARD_MAXIMUM
TOOL_RELEVANCE_FLOOR = 0.25
# Backwards-compatible name: this is now the hard tool-count ceiling, not a top-k ranking policy.
DEFAULT_TOOL_TOP_K = DEFAULT_TOOL_MAXIMUM


DESTRUCTIVE_TOOL_TERMS = (
    "delete",
    "remove",
    "kill",
    "stop",
    "format",
    "send",
    "destroy",
    "terminate",
    "clear",
    "truncate",
    "shutdown",
    "wipe",
    "trash",
    "erase",
    "purge",
    "discard",
    "drop",
)

DESTRUCTIVE_INTENT_ALIASES = {
    "delete": {"delete", "remove", "destroy", "erase", "purge", "trash", "discard", "drop"},
    "remove": {"delete", "remove", "destroy", "erase", "purge", "trash", "discard", "drop"},
    "destroy": {"delete", "remove", "destroy", "erase", "purge", "trash", "discard", "drop"},
    "kill": {"kill", "stop", "terminate", "end", "cancel"},
    "stop": {"kill", "stop", "terminate", "end", "cancel"},
    "terminate": {"kill", "stop", "terminate", "end", "cancel"},
    "format": {"format", "erase", "wipe", "reset"},
    "send": {"send", "email", "submit", "dispatch", "transmit"},
    "trash": {"trash", "delete", "remove", "discard", "purge"},
    "erase": {"erase", "delete", "remove", "purge", "wipe", "wipe out", "trash"},
    "purge": {"purge", "delete", "remove", "trash", "discard", "wipe"},
    "discard": {"discard", "trash", "delete", "remove", "purge"},
    "drop": {"drop", "delete", "remove", "discard", "purge"},
    "wipe": {"wipe", "wipe out", "erase", "purge", "format", "clear"},
    "clear": {"clear", "erase", "wipe", "purge", "truncate"},
    "truncate": {"truncate", "clear", "erase", "wipe"},
    "shutdown": {"shutdown", "stop", "terminate", "kill"},
}


def _request_words(request: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (request or "").lower()))


def _is_destructive_tool(name: str, description: str = "") -> bool:
    compact_words = set(re.findall(r"[a-z0-9]+", name.lower()))
    for term in DESTRUCTIVE_TOOL_TERMS:
        if " " in term:
            if term.replace(" ", "_") in name.lower():
                return True
        elif term in compact_words:
            return True
    return False


def _destructive_intent_matches(request: str, name: str, description: str = "") -> bool:
    if not _is_destructive_tool(name, description):
        return True
    normalized_request = (request or "").lower()
    if "get rid of" in normalized_request:
        return any(
            word in {"delete", "remove", "destroy", "trash", "discard", "purge", "drop"}
            for word in re.findall(r"[a-z0-9]+", f"{name} {description}".lower())
        )
    request_words = _request_words(request)
    searchable_words = set(re.findall(r"[a-z0-9]+", name.lower()))
    destructive_words = searchable_words & set(DESTRUCTIVE_TOOL_TERMS)
    if not destructive_words:
        return False
    for destructive_word in destructive_words:
        if request_words & DESTRUCTIVE_INTENT_ALIASES.get(destructive_word, {destructive_word}):
            return True
    return False


def route_agents(
    user_query: str,
    agents: List[Dict[str, Any]],
    threshold: float = DEFAULT_AGENT_THRESHOLD,
    fallback_count: int = DEFAULT_AGENT_FALLBACK_COUNT,
) -> List[Dict[str, Any]]:
    """
    Return threshold-matching agents, or the best few candidates if none match.

    Each agent dict is expected to contain at least:
        id / name, description
    Optionally pre-computed "embedding".
    """
    ranked = score_agents(user_query, agents)
    return select_ranked_agents(
        ranked,
        threshold=threshold,
        fallback_count=fallback_count,
    )


def select_ranked_agents(
    ranked_agents: Sequence[Dict[str, Any]],
    *,
    threshold: float = DEFAULT_AGENT_THRESHOLD,
    fallback_count: int = DEFAULT_AGENT_FALLBACK_COUNT,
) -> List[Dict[str, Any]]:
    """Select threshold-matched agents or the best few candidates if none match."""
    selected = [agent for agent in ranked_agents if agent["similarity"] >= threshold]
    if selected or not ranked_agents or fallback_count < 1:
        return selected
    return list(ranked_agents[:fallback_count])


def score_agents(user_query: str, agents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return all agents ranked by similarity, including those below the route threshold."""
    if not user_query or not agents:
        return []

    descriptions = [
        agent.get("description") or agent.get("name") or ""
        for agent in agents
        if agent.get("embedding") is None
    ]
    encoded = iter(embed_batch([user_query, *descriptions]))
    q_vec = next(encoded)
    scored = []
    for agent in agents:
        desc = agent.get("description") or agent.get("name") or ""
        a_vec = agent.get("embedding")
        if a_vec is None:
            a_vec = next(encoded)
        scored.append({**agent, "similarity": round(cosine(q_vec, a_vec), 4)})
    scored.sort(key=lambda agent: agent["similarity"], reverse=True)
    return scored


# ---------------------------------------------------------------------------
# Tool Router
# ---------------------------------------------------------------------------

def route_tools(
    request: str,
    tool_names: Sequence[str],
    tool_descriptions: Optional[Dict[str, str]] = None,
    score_threshold: float = DEFAULT_TOOL_SCORE_THRESHOLD,
    minimum: int = DEFAULT_TOOL_MINIMUM,
    maximum: int = DEFAULT_TOOL_MAXIMUM,
    *,
    top_k: Optional[int] = None,
) -> List[str]:
    """
    Return tools above a score threshold, with minimum coverage and a hard cap.
    ``top_k`` remains as a compatibility alias for ``maximum``.
    """
    if top_k is not None:
        maximum = min(maximum, top_k)
    maximum = min(maximum, TOOL_HARD_MAXIMUM)
    if maximum < 1:
        raise ValueError("maximum must be at least 1")
    if minimum < 0:
        raise ValueError("minimum must not be negative")
    effective_threshold = (
        max(score_threshold, TOOL_RELEVANCE_FLOOR)
        if score_threshold >= 0.0
        else score_threshold
    )
    return select_ranked_tools(
        score_tools(request, tool_names, tool_descriptions),
        score_threshold=effective_threshold,
        minimum=minimum,
        maximum=maximum,
        request=request,
        tool_descriptions=tool_descriptions,
    )


def select_ranked_tools(
    ranked_tools: Sequence[Tuple[str, float]],
    *,
    score_threshold: float = DEFAULT_TOOL_SCORE_THRESHOLD,
    minimum: int = DEFAULT_TOOL_MINIMUM,
    maximum: int = DEFAULT_TOOL_MAXIMUM,
    request: Optional[str] = None,
    tool_descriptions: Optional[Dict[str, str]] = None,
) -> List[str]:
    """Apply threshold, minimum coverage, and the hard cap to ranked tools."""
    maximum = min(maximum, TOOL_HARD_MAXIMUM)
    if maximum < 1:
        raise ValueError("maximum must be at least 1")
    if minimum < 0:
        raise ValueError("minimum must not be negative")
    tool_descriptions = tool_descriptions or {}
    eligible = [
        (name, score)
        for name, score in ranked_tools
        if score >= score_threshold
        and (
            not _is_destructive_tool(name, tool_descriptions.get(name, ""))
            or (
                request is not None
                and _destructive_intent_matches(
                    request,
                    name,
                    tool_descriptions.get(name, ""),
                )
            )
        )
    ]
    # Minimum coverage is a minimum, not a reason to include irrelevant tools.
    # Padded results must already pass the relevance threshold.
    return [name for name, _ in eligible[:maximum]]


def score_tools(
    request: str,
    tool_names: Sequence[str],
    tool_descriptions: Optional[Dict[str, str]] = None,
) -> List[Tuple[str, float]]:
    """Debug helper – return (name, similarity) pairs sorted by score."""
    tool_descriptions = tool_descriptions or {}
    ranking_texts = [
        (
            f"{name.replace('_', ' ')}\n"
            f"{tool_descriptions.get(name) or name.replace('_', ' ')}"
        )
        for name in tool_names
    ]
    encoded = embed_batch([request, *ranking_texts])
    r_vec, description_vectors = encoded[0], encoded[1:]
    scored = []
    for name, vector in zip(tool_names, description_vectors):
        description = tool_descriptions.get(name) or name.replace("_", " ")
        if not _destructive_intent_matches(request, name, description):
            scored.append((name, 0.0))
        else:
            similarity = cosine(r_vec, vector)
            request_intent = request.lower()
            tool_intent = (name + " " + description).lower()
            intent_boost = 0.0
            if any(word in request_intent for word in ("find", "search", "locate")) and any(
                word in tool_intent
                for word in ("find", "search", "locate")
            ):
                intent_boost = 0.35
            if "list" in request_intent and "list" in tool_intent:
                intent_boost = max(intent_boost, 0.35)
            if "download" in request_intent and "download" in tool_intent:
                intent_boost = max(intent_boost, 0.35)
            if "refresh" in request_intent and "refresh" in tool_intent:
                intent_boost = max(intent_boost, 0.35)
            if "task list" in request_intent and "task list" in tool_intent:
                intent_boost = max(intent_boost, 0.35)
            scored.append((name, round(max(similarity, intent_boost), 4)))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored
