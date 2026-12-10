"""
Blackboard: Shared workspace for Arya multi-agent orchestration.

Thread-safe, observable shared memory holding the active goal, verified facts,
produced artifacts, step outputs, and scratchpad notes across all participating agents.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional
from uuid import uuid4

logger = logging.getLogger(__name__)


@dataclass
class Fact:
    key: str
    value: Any
    source_agent: str
    source_step_id: Optional[str] = None
    confidence: float = 1.0
    timestamp: float = field(default_factory=time.time)


@dataclass
class Artifact:
    id: str = field(default_factory=lambda: uuid4().hex[:8])
    type: str = "file"  # 'file' | 'directory' | 'data' | 'id' | 'url'
    value: str = ""     # file path, URL, or identifier
    description: str = ""
    created_by: str = ""
    step_id: Optional[str] = None
    timestamp: float = field(default_factory=time.time)


class Blackboard:
    """
    Thread-safe Blackboard shared memory per orchestration run.
    """

    def __init__(self, run_id: str, goal: str = ""):
        self.run_id = run_id
        self.goal = goal
        self._lock = threading.RLock()
        self._facts: Dict[str, Fact] = {}
        self._artifacts: Dict[str, Artifact] = {}
        self._step_outputs: Dict[str, Any] = {}
        self._hypotheses: List[Dict[str, Any]] = []
        self._notes: List[Dict[str, Any]] = []
        self._created_at = time.time()
        self._updated_at = time.time()

    # -----------------------------------------------------------------------
    # Facts API
    # -----------------------------------------------------------------------
    def set_fact(
        self,
        key: str,
        value: Any,
        source_agent: str,
        source_step_id: Optional[str] = None,
        confidence: float = 1.0,
    ) -> None:
        """Store or update a verified fact."""
        with self._lock:
            self._facts[key] = Fact(
                key=key,
                value=value,
                source_agent=source_agent,
                source_step_id=source_step_id,
                confidence=confidence,
                timestamp=time.time(),
            )
            self._updated_at = time.time()

    def get_fact(self, key: str, default: Any = None) -> Any:
        """Retrieve a fact value by key."""
        with self._lock:
            fact = self._facts.get(key)
            return fact.value if fact else default

    def list_facts(self) -> Dict[str, Any]:
        """Return all facts as key-value pairs."""
        with self._lock:
            return {k: f.value for k, f in self._facts.items()}

    def get_all_fact_records(self) -> List[Dict[str, Any]]:
        """Return full metadata for all facts."""
        with self._lock:
            return [asdict(f) for f in self._facts.values()]

    # -----------------------------------------------------------------------
    # Artifacts API
    # -----------------------------------------------------------------------
    def add_artifact(
        self,
        type: str,
        value: str,
        description: str = "",
        created_by: str = "",
        step_id: Optional[str] = None,
    ) -> Artifact:
        """Register a new output artifact."""
        with self._lock:
            art = Artifact(
                type=type,
                value=value,
                description=description,
                created_by=created_by,
                step_id=step_id,
            )
            self._artifacts[art.id] = art
            self._updated_at = time.time()
            return art

    def list_artifacts(self) -> List[Dict[str, Any]]:
        """List all registered artifacts."""
        with self._lock:
            return [asdict(a) for a in self._artifacts.values()]

    # -----------------------------------------------------------------------
    # Step Outputs API
    # -----------------------------------------------------------------------
    def set_step_output(self, step_id: str, output: Any) -> None:
        """Record the final output of a completed step."""
        with self._lock:
            self._step_outputs[step_id] = output
            self._updated_at = time.time()

    def get_step_output(self, step_id: str, default: Any = None) -> Any:
        """Retrieve output of a given step."""
        with self._lock:
            return self._step_outputs.get(step_id, default)

    # -----------------------------------------------------------------------
    # Notes & Scratchpad API
    # -----------------------------------------------------------------------
    def add_note(self, text: str, author: str, step_id: Optional[str] = None) -> None:
        """Add a scratchpad note or observation."""
        with self._lock:
            self._notes.append({
                "text": text,
                "author": author,
                "step_id": step_id,
                "timestamp": time.time(),
            })
            self._updated_at = time.time()

    def get_notes(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._notes)

    # -----------------------------------------------------------------------
    # Summary & Export
    # -----------------------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        """Export snapshot of the blackboard."""
        with self._lock:
            return {
                "run_id": self.run_id,
                "goal": self.goal,
                "facts": {k: asdict(f) for k, f in self._facts.items()},
                "artifacts": [asdict(a) for a in self._artifacts.values()],
                "step_outputs": dict(self._step_outputs),
                "notes": list(self._notes),
                "created_at": self._created_at,
                "updated_at": self._updated_at,
            }

    def render_context_summary(self) -> str:
        """Render readable markdown summary for prompting agents."""
        with self._lock:
            sections = [f"**Goal**: {self.goal}"]
            if self._facts:
                sections.append("**Verified Facts**:\n" + "\n".join(
                    f"- `{k}`: {v.value} (from {v.source_agent})" for k, v in self._facts.items()
                ))
            if self._artifacts:
                sections.append("**Artifacts**:\n" + "\n".join(
                    f"- [{a.type}] {a.value} - {a.description} (by {a.created_by})" for a in self._artifacts.values()
                ))
            if self._step_outputs:
                sections.append("**Step Outcomes**:\n" + "\n".join(
                    f"- **{step_id}**: {summary}" for step_id, summary in self._step_outputs.items()
                ))
            return "\n\n".join(sections)
