"""
Phase 4 Unit & Integration Tests:
- Verifier acceptance criteria engine (deterministic & semantic strategies)
- Peer-to-peer agent communication (`ask_agent`)
- Cycle detection & recursion depth limit in peer communication
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend.agent.blackboard import Blackboard
from backend.agent.verifier import CriterionResult, VerificationResult, Verifier
from backend.tools.peer_tools import _active_peer_stack, ask_agent


# ---------------------------------------------------------------------------
# 1. Verifier Tests
# ---------------------------------------------------------------------------

def test_verifier_deterministic_criteria(tmp_path: Path):
    verifier = Verifier()

    # Create dummy target file
    test_file = tmp_path / "output_report.pdf"
    test_file.write_text("Report Content", encoding="utf-8")

    criteria = [
        f"file exists: {test_file}",
        "contains: successfully generated",
        "matches: [0-9]+\\s+records",
        "exit code 0",
    ]
    summary = "Process completed: successfully generated 42 records without error."

    res: VerificationResult = verifier.verify_criteria(
        criteria=criteria,
        result_summary=summary,
    )

    assert res.passed is True
    assert res.score == 1.0
    assert len(res.details) == 4
    for d in res.details:
        assert d.passed is True
        assert d.strategy == "deterministic"


def test_verifier_deterministic_failure(tmp_path: Path):
    verifier = Verifier()
    missing_file = tmp_path / "does_not_exist.txt"

    criteria = [
        f"file exists: {missing_file}",
        "contains: expected_token_missing",
    ]
    summary = "No files created."

    res = verifier.verify_criteria(criteria=criteria, result_summary=summary)
    assert res.passed is False
    assert res.score == 0.0
    assert any("not found" in d.reason.lower() for d in res.details)


def test_verifier_semantic_evaluation():
    class FakeModel:
        def invoke(self, messages):
            return MagicMock(content='[{"criterion": "Summary includes executive conclusions", "passed": true, "reason": "Conclusions present."}]')

    verifier = Verifier(model=FakeModel())
    criteria = ["Summary includes executive conclusions"]
    res = verifier.verify_criteria(criteria=criteria, result_summary="Executive conclusions: all targets achieved.")

    assert res.passed is True
    assert res.score == 1.0
    assert res.details[0].strategy == "semantic"


def test_verifier_semantic_llm_failure_is_unverified():
    class FailedModel:
        def invoke(self, messages):
            raise RuntimeError("provider unavailable")

    verifier = Verifier(model=FailedModel())
    res = verifier.verify_criteria(
        criteria=["Summary includes executive conclusions"],
        result_summary="Executive conclusions: targets achieved.",
    )

    assert res.passed is False
    assert res.status == "unverified"
    assert res.details[0].status == "unverified"
    assert "unavailable" in res.details[0].reason.lower()


def test_verifier_semantic_invalid_json_is_unverified():
    class InvalidJsonModel:
        def invoke(self, messages):
            return MagicMock(content="this is not valid JSON")

    verifier = Verifier(model=InvalidJsonModel())
    res = verifier.verify_criteria(
        criteria=["Summary includes executive conclusions"],
        result_summary="Executive conclusions: targets achieved.",
    )

    assert res.passed is False
    assert res.status == "unverified"
    assert res.details[0].status == "unverified"


# ---------------------------------------------------------------------------
# 2. Peer Agent Communication Tests (`ask_agent`)
# ---------------------------------------------------------------------------

def test_ask_agent_cycle_detection(monkeypatch):
    _active_peer_stack.clear()
    _active_peer_stack.append("machine")

    # machine asking machine -> circular
    res = ask_agent("machine", "Need help from myself")
    assert res.get("status") == "failed"
    assert "circular" in res.get("error", "").lower()

    _active_peer_stack.clear()


def test_ask_agent_depth_limit(monkeypatch):
    _active_peer_stack.clear()
    _active_peer_stack.extend(["agent_1", "agent_2"])

    # 3rd hop -> exceeds MAX_PEER_DEPTH (2)
    res = ask_agent("browser", "Do another hop")
    assert res.get("status") == "failed"
    assert "maximum peer delegation depth" in res.get("error", "").lower()

    _active_peer_stack.clear()


def test_ask_agent_successful_call(monkeypatch):
    _active_peer_stack.clear()

    # Mock _run_specialist
    def mock_run_specialist(**kwargs):
        return {
            "status": "done",
            "summary": "Peer answer for: " + kwargs.get("request", ""),
            "artifacts": [],
        }

    monkeypatch.setattr("backend.agent.orchestrator._run_specialist", mock_run_specialist)
    monkeypatch.setattr("backend.agent.orchestrator._get_specialist_tools", lambda *a, **k: ([], []))

    res = ask_agent("web_researcher", "What is the capital of France?")
    assert res.get("status") == "done"
    assert "Peer answer for: What is the capital of France?" in res.get("summary", "")
    assert len(_active_peer_stack) == 0
