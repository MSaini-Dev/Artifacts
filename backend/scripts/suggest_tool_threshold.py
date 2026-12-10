"""Suggest a tool-routing score threshold from a small labeled JSON dataset."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Sequence, Set, Tuple

from backend.agent.routers import (
    DEFAULT_TOOL_MAXIMUM,
    DEFAULT_TOOL_MINIMUM,
    DEFAULT_TOOL_SCORE_THRESHOLD,
    TOOL_HARD_MAXIMUM,
    score_tools,
    select_ranked_tools,
)
from backend.tools.features import REGISTRY_FILE

RankedExample = Tuple[Sequence[Tuple[str, float]], Set[str]]


def suggest_threshold(
    examples: Sequence[RankedExample],
    *,
    minimum: int = DEFAULT_TOOL_MINIMUM,
    maximum: int = DEFAULT_TOOL_MAXIMUM,
    default_threshold: float = DEFAULT_TOOL_SCORE_THRESHOLD,
) -> Dict[str, Any]:
    """Choose the threshold with the best micro-F1 over labeled examples."""
    if not examples:
        raise ValueError("At least one labeled example is required.")
    if minimum < 0:
        raise ValueError("minimum must not be negative.")
    if maximum < 1:
        raise ValueError("maximum must be at least 1.")

    maximum = min(maximum, TOOL_HARD_MAXIMUM)
    thresholds = {-1.0, 1.000001}
    for ranked, relevant in examples:
        names = {name for name, _ in ranked}
        if not relevant or not relevant.issubset(names):
            raise ValueError("Each example must label at least one candidate tool.")
        for _, score in ranked:
            thresholds.add(score)

    results = []
    for threshold in sorted(thresholds):
        true_positives = false_positives = false_negatives = 0
        for ranked, relevant in examples:
            selected = set(select_ranked_tools(
                ranked,
                score_threshold=threshold,
                minimum=minimum,
                maximum=maximum,
            ))
            true_positives += len(selected & relevant)
            false_positives += len(selected - relevant)
            false_negatives += len(relevant - selected)

        precision = (
            true_positives / (true_positives + false_positives)
            if true_positives + false_positives
            else 0.0
        )
        recall = (
            true_positives / (true_positives + false_negatives)
            if true_positives + false_negatives
            else 0.0
        )
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
        results.append({
            "threshold": threshold,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        })

    return max(
        results,
        key=lambda result: (
            result["f1"],
            result["precision"],
            result["recall"],
            -abs(result["threshold"] - default_threshold),
        ),
    )


def _read_dataset(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("The routing dataset must be a JSON array.")
    return data


def _read_descriptions() -> Dict[str, str]:
    registry = json.loads(REGISTRY_FILE.read_text(encoding="utf-8"))
    tools = registry.get("tools")
    if not isinstance(tools, dict):
        raise ValueError(f"No tools are defined in {REGISTRY_FILE}.")
    return {
        name: info.get("description") or name
        for name, info in tools.items()
        if isinstance(info, dict)
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "tests"
        / "data"
        / "tool_routing_labels.json",
    )
    parser.add_argument("--minimum", type=int, default=DEFAULT_TOOL_MINIMUM)
    parser.add_argument("--maximum", type=int, default=DEFAULT_TOOL_MAXIMUM)
    args = parser.parse_args()

    descriptions = _read_descriptions()
    scored_examples = []
    for item in _read_dataset(args.dataset):
        query = item["query"]
        candidates = item["candidate_tools"]
        relevant = set(item["relevant_tools"])
        missing = (set(candidates) | relevant) - descriptions.keys()
        if missing:
            raise ValueError(f"Dataset references unknown tools: {sorted(missing)}")
        ranked = score_tools(query, candidates, descriptions)
        scored_examples.append((ranked, relevant))

    suggestion = suggest_threshold(
        scored_examples,
        minimum=args.minimum,
        maximum=args.maximum,
    )
    print(json.dumps({
        "suggested_threshold": suggestion["threshold"],
        "default_threshold": DEFAULT_TOOL_SCORE_THRESHOLD,
        "embedding_backend": os.environ.get(
            "ARYA_EMBEDDING_BACKEND",
            "sentence_transformers",
        ),
        "minimum_tools": args.minimum,
        "maximum_tools": min(args.maximum, TOOL_HARD_MAXIMUM),
        "metrics": {
            key: suggestion[key]
            for key in ("precision", "recall", "f1")
        },
        "labeled_examples": len(scored_examples),
        "note": "Validate this suggestion against representative production tasks before changing defaults.",
    }, indent=2))


if __name__ == "__main__":
    main()
