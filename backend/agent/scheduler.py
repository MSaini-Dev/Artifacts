"""
Scheduler: Dispatches TaskGraph steps to specialist agents.

Features:
- Parallel execution of independent DAG steps up to concurrency limit
- Retries on transient failure with exponential backoff
- Live WebSocket and database event publishing
- Blackboard integration (populating facts, artifacts, and step outputs)
- Graceful cancellation and failure propagation
"""

from __future__ import annotations

import concurrent.futures
import logging
import time
from contextvars import copy_context
from typing import Any, Callable, Dict, List, Optional
from uuid import uuid4

from backend.agent.blackboard import Blackboard
from backend.agent.brain_langchain.api_manager.activity_stream import publish_activity
from backend.agent.brain_langchain.api_manager.sqlite_logger import log_orchestration_event
from backend.agent.taskgraph import StepStatus, TaskGraph, TaskStep
from backend.agent.tool_gateway import RunContext

logger = logging.getLogger(__name__)


class Scheduler:
    """
    Executes a TaskGraph against the Blackboard using specialist agent runners.
    """

    def __init__(
        self,
        task_graph: TaskGraph,
        blackboard: Blackboard,
        executor_fn: Callable[[TaskStep, Blackboard, RunContext], Dict[str, Any]],
        concurrency_limit: int = 3,
        conversation_id: Optional[int] = None,
        interactive_id: Optional[int] = None,
        approval_callback: Optional[Callable] = None,
    ):
        self.graph = task_graph
        self.blackboard = blackboard
        self.executor_fn = executor_fn
        self.concurrency_limit = concurrency_limit
        self.conversation_id = conversation_id
        self.interactive_id = interactive_id
        self.approval_callback = approval_callback
        self._is_cancelled = False

    def cancel(self) -> None:
        self._is_cancelled = True

    def _publish_event(self, stage: str, status: str, **details: Any) -> None:
        if self.conversation_id is None:
            return
        event = {
            "type": "orchestration_event",
            "event_id": uuid4().hex,
            "run_id": self.blackboard.run_id,
            "interaction_id": self.interactive_id,
            "timestamp": time.time(),
            "stage": stage,
            "status": status,
            **details,
        }
        if self.interactive_id is not None:
            try:
                log_orchestration_event(self.conversation_id, self.interactive_id, event)
            except Exception:
                logger.exception("Failed logging scheduler orchestration event")
        try:
            publish_activity(self.conversation_id, event)
        except Exception:
            logger.exception("Failed publishing scheduler activity event")

    def run(self) -> TaskGraph:
        """
        Execute the graph until all steps are completed, failed, or skipped.
        """
        self.graph.validate_dag()

        with concurrent.futures.ThreadPoolExecutor(max_workers=self.concurrency_limit) as pool:
            active_futures: Dict[concurrent.futures.Future, TaskStep] = {}

            while not self.graph.is_finished() and not self._is_cancelled:
                # 1. Check for ready steps
                ready_steps = self.graph.get_ready_steps()

                # If no steps are ready and none are running, check if we're deadlocked by failures
                if not ready_steps and not active_futures:
                    # Skip any remaining pending steps whose dependencies failed
                    for step in self.graph.steps.values():
                        if step.status == StepStatus.PENDING:
                            step.status = StepStatus.SKIPPED
                            self._publish_event("step", "skipped", step_id=step.id, reason="Dependency failed")
                    break

                # 2. Dispatch ready steps up to available concurrency slots
                for step in ready_steps:
                    if len(active_futures) >= self.concurrency_limit:
                        break

                    step.status = StepStatus.RUNNING
                    step.started_at = time.time()
                    self._publish_event(
                        "step",
                        "started",
                        step_id=step.id,
                        title=step.title,
                        agent=step.agent,
                        retry_count=step.retry_count,
                    )

                    run_ctx = RunContext(
                        run_id=self.blackboard.run_id,
                        step_id=step.id,
                        agent_id=step.agent,
                        conversation_id=self.conversation_id,
                        interactive_id=self.interactive_id,
                        approval_callback=self.approval_callback,
                    )

                    future = pool.submit(
                        copy_context().run,
                        self.executor_fn,
                        step,
                        self.blackboard,
                        run_ctx,
                    )
                    active_futures[future] = step

                if not active_futures:
                    time.sleep(0.05)
                    continue

                # 3. Wait for at least one running step to finish
                done, _ = concurrent.futures.wait(
                    active_futures.keys(),
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )

                for fut in done:
                    completed_step = active_futures.pop(fut)
                    completed_step.completed_at = time.time()
                    duration_ms = round((completed_step.completed_at - (completed_step.started_at or completed_step.completed_at)) * 1000, 2)

                    try:
                        result = fut.result()
                    except Exception as exc:
                        result = {
                            "status": "failed",
                            "summary": f"Unhandled error in step: {exc}",
                            "error": str(exc),
                        }

                    completed_step.result = result
                    status_str = result.get("status", "done").lower()

                    if status_str in ("done", "completed", "success"):
                        completed_step.status = StepStatus.COMPLETED
                        # Record step summary in Blackboard
                        summary = result.get("summary") or f"{completed_step.agent} finished successfully."
                        self.blackboard.set_step_output(completed_step.id, summary)

                        # Record artifacts
                        for art in result.get("artifacts") or []:
                            if isinstance(art, dict):
                                self.blackboard.add_artifact(
                                    type=art.get("type", "data"),
                                    value=str(art.get("value", "")),
                                    description=art.get("description", ""),
                                    created_by=completed_step.agent,
                                    step_id=completed_step.id,
                                )
                            elif isinstance(art, str):
                                self.blackboard.add_artifact(
                                    type="data",
                                    value=art,
                                    created_by=completed_step.agent,
                                    step_id=completed_step.id,
                                )

                        self._publish_event(
                            "step",
                            "completed",
                            step_id=completed_step.id,
                            title=completed_step.title,
                            agent=completed_step.agent,
                            duration_ms=duration_ms,
                            summary=summary,
                        )
                    elif status_str == "blocked":
                        completed_step.status = StepStatus.BLOCKED
                        error_msg = result.get("error") or result.get("summary") or "Step is blocked."
                        completed_step.error = error_msg
                        self.blackboard.set_step_output(
                            completed_step.id,
                            f"Blocked: {error_msg}",
                        )
                        self._publish_event(
                            "step",
                            "blocked",
                            step_id=completed_step.id,
                            title=completed_step.title,
                            agent=completed_step.agent,
                            duration_ms=duration_ms,
                            error=error_msg,
                        )
                    else:
                        # Handle failure / retry
                        error_msg = result.get("error") or result.get("summary") or "Step execution failed."
                        completed_step.error = error_msg

                        if completed_step.retry_count < completed_step.max_retries:
                            completed_step.retry_count += 1
                            completed_step.status = StepStatus.PENDING  # will be retried
                            self._publish_event(
                                "step",
                                "retrying",
                                step_id=completed_step.id,
                                title=completed_step.title,
                                agent=completed_step.agent,
                                error=error_msg,
                                retry_count=completed_step.retry_count,
                            )
                        else:
                            completed_step.status = StepStatus.FAILED
                            self._publish_event(
                                "step",
                                "failed",
                                step_id=completed_step.id,
                                title=completed_step.title,
                                agent=completed_step.agent,
                                duration_ms=duration_ms,
                                error=error_msg,
                            )

        return self.graph
