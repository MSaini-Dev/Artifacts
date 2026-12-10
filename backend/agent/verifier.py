"""
Verifier: Acceptance Criteria & Output Verification Engine.

Evaluates task and step completion against defined acceptance criteria using:
1. Deterministic checks (file existence, file size, substring/regex match, exit code)
2. Semantic LLM verification for natural language acceptance criteria
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from langchain_core.messages import HumanMessage, SystemMessage

from backend.agent.blackboard import Blackboard
from backend.agent.context_manager import ContextManager
from backend.agent.brain_langchain import BrainChatModel

logger = logging.getLogger(__name__)


@dataclass
class CriterionResult:
    criterion: str
    passed: bool
    reason: str
    strategy: str  # 'deterministic' | 'semantic'
    status: str = "passed"


@dataclass
class VerificationResult:
    passed: bool
    score: float
    details: List[CriterionResult] = field(default_factory=list)
    summary: str = ""
    status: str = "passed"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "score": self.score,
            "summary": self.summary,
            "details": [asdict(d) for d in self.details],
            "status": self.status,
        }


class Verifier:
    """
    Acceptance criteria verifier for multi-agent steps and DAG execution.
    """

    def __init__(self, model: Optional[BrainChatModel] = None):
        self.model = model or BrainChatModel(temperature=0.0)
        self.context_manager = ContextManager(self.model)

    def verify_deterministic(self, criterion: str, context_text: str) -> Optional[CriterionResult]:
        """Attempt to verify criterion using deterministic heuristics."""
        crit = criterion.strip()

        # 1. File existence checks: "file exists: <path>", "file <path> exists"
        file_match = re.search(r"(?:file\s+exists:\s*|file\s+)(['\"]?)([^'\"\n\r]+)\1\s*(?:exists)?", crit, re.IGNORECASE)
        if file_match and ("exists" in crit.lower() or "created" in crit.lower()):
            candidate = file_match.group(2).strip()
            # Clean trailing punctuation
            candidate = re.sub(r"[.,;]+$", "", candidate).strip()
            p = Path(candidate)
            if p.exists() and p.is_file():
                return CriterionResult(
                    criterion=crit,
                    passed=True,
                    reason=f"Verified file exists on disk: {p}",
                    strategy="deterministic",
                    status="passed",
                )
            elif not p.exists() and not p.is_absolute():
                # check relative to cwd
                cwd_p = Path.cwd() / candidate
                if cwd_p.exists():
                    return CriterionResult(
                        criterion=crit,
                        passed=True,
                        reason=f"Verified file exists at {cwd_p}",
                        strategy="deterministic",
                    )
            return CriterionResult(
                criterion=crit,
                passed=False,
                reason=f"File not found at specified path: {candidate}",
                strategy="deterministic",
                status="failed",
            )

        # 2. Substring match: "contains: <text>"
        contains_match = re.search(r"^contains:\s*(.+)$", crit, re.IGNORECASE)
        if contains_match:
            sub = contains_match.group(1).strip().strip("'\"")
            passed = sub in context_text
            return CriterionResult(
                criterion=crit,
                passed=passed,
                reason=f"Text substring '{sub}' {'found' if passed else 'missing'} in output",
                strategy="deterministic",
                status="passed" if passed else "failed",
            )

        # 3. Regex match: "matches: <pattern>"
        regex_match = re.search(r"^matches:\s*(.+)$", crit, re.IGNORECASE)
        if regex_match:
            pat = regex_match.group(1).strip()
            passed = bool(re.search(pat, context_text))
            return CriterionResult(
                criterion=crit,
                passed=passed,
                reason=f"Regex pattern '{pat}' {'matched' if passed else 'did not match'} in output",
                strategy="deterministic",
                status="passed" if passed else "failed",
            )

        # 4. Exit code 0 check
        if "exit code 0" in crit.lower() or "no error" in crit.lower():
            # Check for non-zero exit codes or explicit failure signals (ignore 'without error', 'no error')
            has_error = bool(re.search(r"\b(failed|exception|denied|returncode\s*[1-9]|exit code\s*[1-9]|error:\s*)\b", context_text, re.IGNORECASE))
            return CriterionResult(
                criterion=crit,
                passed=not has_error,
                reason="No failure indicated in output" if not has_error else "Failure or non-zero exit code detected in output",
                strategy="deterministic",
                status="passed" if not has_error else "failed",
            )

        return None

    def verify_criteria(
        self,
        criteria: List[str],
        result_summary: str,
        artifacts: Optional[List[Dict[str, Any]]] = None,
        blackboard: Optional[Blackboard] = None,
    ) -> VerificationResult:
        """
        Evaluate a list of acceptance criteria against the output, artifacts, and blackboard.
        """
        if not criteria:
            return VerificationResult(
                passed=True,
                score=1.0,
                summary="No criteria specified.",
                status="passed",
            )

        combined_context = [f"Result Summary:\n{result_summary}"]
        if artifacts:
            combined_context.append("Artifacts:\n" + "\n".join(str(a) for a in artifacts))
        if blackboard:
            combined_context.append("Blackboard Facts:\n" + str(blackboard.list_facts()))

        full_context_text = "\n\n".join(combined_context)
        details: List[CriterionResult] = []

        unresolved_criteria: List[str] = []

        # 1. Run deterministic checks first
        for crit in criteria:
            res = self.verify_deterministic(crit, full_context_text)
            if res is not None:
                details.append(res)
            else:
                unresolved_criteria.append(crit)

        # 2. Run semantic LLM evaluation for unresolved criteria
        if unresolved_criteria:
            prompt = (
                "You are an acceptance criteria auditor. Evaluate each criterion against the provided task context.\n"
                "Return a JSON array of objects with schema: [{\"criterion\": \"...\", \"passed\": true|false, \"reason\": \"...\"}].\n"
                "Do NOT wrap in markdown.\n\n"
                f"Task Context:\n{full_context_text}\n\n"
                "Criteria to evaluate:\n" + "\n".join(f"- {c}" for c in unresolved_criteria)
            )
            try:
                messages = self.context_manager.prepare([
                    SystemMessage(content="You are a strict verification auditor. Output valid JSON only."),
                    HumanMessage(content=prompt),
                ])
                response = self.model.invoke(messages)
                self.context_manager.record_usage(response)
                text = str(response.content).strip()
                if text.startswith("```"):
                    text = text.strip("`")
                    if text.lower().startswith("json"):
                        text = text[4:].lstrip()
                import json
                items = json.loads(text)
                if isinstance(items, list):
                    returned = {
                        str(item.get("criterion"))
                        for item in items
                        if isinstance(item, dict) and item.get("criterion")
                    }
                    missing = [c for c in unresolved_criteria if c not in returned]
                    if missing:
                        raise ValueError(
                            "Semantic verifier omitted criteria: "
                            + "; ".join(missing)
                        )
                    for item in items:
                        details.append(CriterionResult(
                            criterion=item.get("criterion", "unspecified"),
                            passed=bool(item.get("passed", False)),
                            reason=item.get("reason", ""),
                            strategy="semantic",
                            status="passed" if bool(item.get("passed", False)) else "failed",
                        ))
                else:
                    raise ValueError("Semantic verifier returned a non-array JSON result.")
            except Exception as exc:
                logger.warning("Semantic verification unavailable: %s", exc)
                for c in unresolved_criteria:
                    details.append(CriterionResult(
                        criterion=c,
                        passed=False,
                        reason=f"Verification unavailable: {exc}",
                        strategy="semantic",
                        status="unverified",
                    ))

        unverified = any(d.status == "unverified" for d in details)
        passed_count = sum(1 for d in details if d.passed)
        total = len(details)
        score = round(passed_count / total, 2) if total > 0 else 1.0
        all_passed = passed_count == total and not unverified
        status = "unverified" if unverified else ("passed" if all_passed else "failed")

        summary = (
            "Acceptance criteria verification was unavailable."
            if unverified
            else f"{passed_count}/{total} acceptance criteria passed."
        )
        return VerificationResult(
            passed=all_passed,
            score=score,
            details=details,
            summary=summary,
            status=status,
        )
