"""
TaskGraph: Dynamic DAG model for multi-step multi-agent orchestration.

Handles step dependencies, topological ordering, cycle validation,
ready-step computation for parallel execution, and state serialization.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    BLOCKED = "blocked"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class TaskStep:
    id: str
    title: str
    agent: str
    instruction: str
    dependencies: List[str] = field(default_factory=list)
    inputs: List[str] = field(default_factory=list)
    acceptance_criteria: List[str] = field(default_factory=list)
    status: StepStatus = StepStatus.PENDING
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 2
    started_at: Optional[float] = None
    completed_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> TaskStep:
        raw = dict(data)
        if "status" in raw and isinstance(raw["status"], str):
            raw["status"] = StepStatus(raw["status"])
        return cls(**raw)


class TaskGraph:
    """
    Directed Acyclic Graph (DAG) representing an orchestration plan.
    """

    def __init__(self, steps: Optional[List[TaskStep]] = None):
        self.steps: Dict[str, TaskStep] = {}
        if steps:
            for s in steps:
                self.add_step(s)

    def add_step(self, step: TaskStep) -> None:
        self.steps[step.id] = step

    def get_step(self, step_id: str) -> Optional[TaskStep]:
        return self.steps.get(step_id)

    def validate_dag(self) -> bool:
        """
        Validate that the graph has no cycles and all dependencies exist.
        Raises ValueError if a cycle or missing dependency is found.
        """
        # 1. Check missing dependencies
        for step_id, step in self.steps.items():
            for dep in step.dependencies:
                if dep not in self.steps:
                    raise ValueError(f"Step '{step_id}' depends on non-existent step '{dep}'")

        # 2. Check for cycles via DFS coloring: 0=unvisited, 1=visiting, 2=visited
        visited: Dict[str, int] = {k: 0 for k in self.steps}

        def dfs(node: str, path: List[str]) -> None:
            visited[node] = 1
            for dep in self.steps[node].dependencies:
                if visited[dep] == 1:
                    cycle = " -> ".join(path + [dep])
                    raise ValueError(f"Cyclic dependency detected in TaskGraph: {cycle}")
                if visited[dep] == 0:
                    dfs(dep, path + [dep])
            visited[node] = 2

        for node in self.steps:
            if visited[node] == 0:
                dfs(node, [node])

        return True

    def get_ready_steps(self) -> List[TaskStep]:
        """
        Return steps that are PENDING and whose dependencies are all COMPLETED.
        """
        ready: List[TaskStep] = []
        for step in self.steps.values():
            if step.status != StepStatus.PENDING:
                continue

            # Check if all dependencies are satisfied
            deps_met = all(
                self.steps[dep].status == StepStatus.COMPLETED
                for dep in step.dependencies
                if dep in self.steps
            )
            if deps_met:
                ready.append(step)

        return ready

    def topological_sort(self) -> List[TaskStep]:
        """Return steps sorted in topological order."""
        self.validate_dag()
        visited: Set[str] = set()
        order: List[TaskStep] = []

        def dfs(node_id: str):
            visited.add(node_id)
            for dep in self.steps[node_id].dependencies:
                if dep not in visited:
                    dfs(dep)
            order.append(self.steps[node_id])

        for node_id in self.steps:
            if node_id not in visited:
                dfs(node_id)

        return order

    def is_finished(self) -> bool:
        """Return True if all steps are completed, blocked, skipped, or failed."""
        if not self.steps:
            return True

        for step in self.steps.values():
            if step.status in (StepStatus.PENDING, StepStatus.RUNNING):
                return False
        return True

    def has_failures(self) -> bool:
        """Return True if any step is in FAILED state."""
        return any(s.status == StepStatus.FAILED for s in self.steps.values())

    def progress_summary(self) -> Dict[str, int]:
        counts = {s.value: 0 for s in StepStatus}
        for step in self.steps.values():
            counts[step.status.value] += 1
        return counts

    def to_dict(self) -> Dict[str, Any]:
        return {
            "steps": [s.to_dict() for s in self.steps.values()],
            "progress": self.progress_summary(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> TaskGraph:
        raw_steps = data.get("steps", [])
        steps = [TaskStep.from_dict(s) for s in raw_steps]
        return cls(steps=steps)
