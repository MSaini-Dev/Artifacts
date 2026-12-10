"""
Phase 2 Unit & Integration Tests:
- Blackboard shared state, thread-safety, facts provenance, artifact registration
- TaskGraph DAG validation, cycle detection, ready steps, topological sort
- Scheduler parallel execution, retries, failure propagation, event publishing
- Arya Planner end-to-end (plan -> schedule -> observe -> replan -> synthesize)
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest

from backend.agent.blackboard import Blackboard
from backend.agent.planner import AryaPlanner
from backend.agent import orchestrator as orchestrator_module
from backend.agent import planner as planner_module
from backend.agent.scheduler import Scheduler
from backend.agent.taskgraph import StepStatus, TaskGraph, TaskStep
from backend.agent.tool_gateway import RunContext


# ---------------------------------------------------------------------------
# 1. Blackboard Tests
# ---------------------------------------------------------------------------

def test_blackboard_state_and_provenance():
    bb = Blackboard(run_id="run_bb_1", goal="Download files and organize")
    assert bb.goal == "Download files and organize"

    # Set facts with provenance
    bb.set_fact("folder_id", "folder_xyz123", source_agent="google_cloud", source_step_id="step_1")
    bb.set_fact("file_count", 5, source_agent="google_cloud")

    assert bb.get_fact("folder_id") == "folder_xyz123"
    assert bb.get_fact("file_count") == 5
    assert bb.get_fact("non_existent", "default_val") == "default_val"

    # Artifacts
    art = bb.add_artifact(
        type="file",
        value="/path/to/download.zip",
        description="Downloaded archive",
        created_by="google_cloud",
        step_id="step_1",
    )
    assert art.type == "file"
    assert len(bb.list_artifacts()) == 1

    # Step outputs & notes
    bb.set_step_output("step_1", "Downloaded 5 files successfully.")
    bb.add_note("Folder contained subdirectories", author="google_cloud")

    summary = bb.render_context_summary()
    assert "folder_xyz123" in summary
    assert "download.zip" in summary
    assert "Downloaded 5 files successfully." in summary

    d = bb.to_dict()
    assert d["run_id"] == "run_bb_1"
    assert "folder_id" in d["facts"]


def test_blackboard_concurrent_writes():
    bb = Blackboard(run_id="run_concurrent")

    def worker(idx: int):
        for i in range(50):
            bb.set_fact(f"worker_{idx}_{i}", i, source_agent=f"agent_{idx}")
            bb.add_artifact(type="data", value=f"val_{idx}_{i}", created_by=f"agent_{idx}")
            bb.add_note(f"note_{idx}_{i}", author=f"agent_{idx}")

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(bb.list_facts()) == 250
    assert len(bb.list_artifacts()) == 250
    assert len(bb.get_notes()) == 250


# ---------------------------------------------------------------------------
# 2. TaskGraph DAG Validation & Ready Steps Tests
# ---------------------------------------------------------------------------

def test_taskgraph_dag_and_topological_sort():
    step1 = TaskStep(id="step_1", title="Search Drive", agent="google_cloud", instruction="Find folder")
    step2 = TaskStep(id="step_2", title="Download Items", agent="google_cloud", instruction="Download", dependencies=["step_1"])
    step3 = TaskStep(id="step_3", title="Unzip on Desktop", agent="machine", instruction="Extract zip", dependencies=["step_2"])

    tg = TaskGraph(steps=[step1, step2, step3])
    assert tg.validate_dag() is True

    order = tg.topological_sort()
    assert [s.id for s in order] == ["step_1", "step_2", "step_3"]

    # Initially only step_1 is ready
    ready = tg.get_ready_steps()
    assert len(ready) == 1
    assert ready[0].id == "step_1"

    # When step_1 completes, step_2 becomes ready
    step1.status = StepStatus.COMPLETED
    ready = tg.get_ready_steps()
    assert [s.id for s in ready] == ["step_2"]


def test_taskgraph_cycle_detection():
    step1 = TaskStep(id="s1", title="A", agent="machine", instruction="A", dependencies=["s2"])
    step2 = TaskStep(id="s2", title="B", agent="machine", instruction="B", dependencies=["s1"])
    tg = TaskGraph(steps=[step1, step2])

    with pytest.raises(ValueError, match="Cyclic dependency"):
        tg.validate_dag()


def test_taskgraph_missing_dependency():
    step1 = TaskStep(id="s1", title="A", agent="machine", instruction="A", dependencies=["missing_step"])
    tg = TaskGraph(steps=[step1])

    with pytest.raises(ValueError, match="non-existent step"):
        tg.validate_dag()


# ---------------------------------------------------------------------------
# 3. Scheduler Parallel Execution & Retries Tests
# ---------------------------------------------------------------------------

def test_scheduler_parallel_execution():
    # 2 independent steps (run parallel) -> 1 dependent step
    s1 = TaskStep(id="s1", title="Fetch Info 1", agent="web_researcher", instruction="Task 1")
    s2 = TaskStep(id="s2", title="Fetch Info 2", agent="google_cloud", instruction="Task 2")
    s3 = TaskStep(id="s3", title="Combine Reports", agent="machine", instruction="Combine", dependencies=["s1", "s2"])

    tg = TaskGraph(steps=[s1, s2, s3])
    bb = Blackboard(run_id="test_sched")

    executed_order: list[str] = []

    def mock_executor(step: TaskStep, blackboard: Blackboard, ctx: RunContext) -> Dict[str, Any]:
        time.sleep(0.05)
        executed_order.append(step.id)
        return {
            "status": "done",
            "summary": f"Finished {step.id}",
            "artifacts": [{"type": "data", "value": f"result_{step.id}"}],
        }

    scheduler = Scheduler(
        task_graph=tg,
        blackboard=bb,
        executor_fn=mock_executor,
        concurrency_limit=2,
    )
    result_graph = scheduler.run()

    assert result_graph.is_finished() is True
    assert not result_graph.has_failures()
    assert s1.status == StepStatus.COMPLETED
    assert s2.status == StepStatus.COMPLETED
    assert s3.status == StepStatus.COMPLETED

    # s1 and s2 must execute before s3
    assert executed_order.index("s1") < executed_order.index("s3")
    assert executed_order.index("s2") < executed_order.index("s3")
    assert len(bb.list_artifacts()) == 3


def test_scheduler_retries_and_failure():
    # Step that fails once then succeeds on retry
    s_retry = TaskStep(id="s_retry", title="Retryable", agent="machine", instruction="Retry test", max_retries=2)
    tg = TaskGraph(steps=[s_retry])
    bb = Blackboard(run_id="test_retry")

    attempts = 0

    def mock_executor(step: TaskStep, blackboard: Blackboard, ctx: RunContext) -> Dict[str, Any]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return {"status": "failed", "error": "Transient connection error"}
        return {"status": "done", "summary": "Success on retry"}

    scheduler = Scheduler(
        task_graph=tg,
        blackboard=bb,
        executor_fn=mock_executor,
    )
    scheduler.run()

    assert s_retry.status == StepStatus.COMPLETED
    assert s_retry.retry_count == 1
    assert attempts == 2


def test_scheduler_failure_propagation():
    # If root step fails permanently, dependent step is skipped
    s_root = TaskStep(id="s_root", title="Root", agent="machine", instruction="Fail", max_retries=1)
    s_dep = TaskStep(id="s_dep", title="Dependent", agent="machine", instruction="Dep", dependencies=["s_root"])

    tg = TaskGraph(steps=[s_root, s_dep])
    bb = Blackboard(run_id="test_fail_prop")

    def mock_executor(step: TaskStep, blackboard: Blackboard, ctx: RunContext) -> Dict[str, Any]:
        return {"status": "failed", "error": "Fatal crash"}

    scheduler = Scheduler(
        task_graph=tg,
        blackboard=bb,
        executor_fn=mock_executor,
    )
    scheduler.run()

    assert s_root.status == StepStatus.FAILED
    assert s_dep.status == StepStatus.SKIPPED


# ---------------------------------------------------------------------------
# 4. Arya Planner End-to-End Test
# ---------------------------------------------------------------------------

def test_planner_direct_answer_flow(monkeypatch):
    seen = {}

    class FakeModel:
        def invoke(self, messages):
            seen["user_message"] = messages[1].content
            return MagicMock(content='{"thought": "Greeting", "direct_answer": "Hello! How can I assist you today?", "steps": []}')

    planner = AryaPlanner(goal="Hello")
    planner.model = FakeModel()

    answer = planner.plan_and_execute()
    assert answer == "Hello! How can I assist you today?"
    assert seen["user_message"] == "Hello"


def test_planner_sends_only_the_step_instruction_to_specialist(monkeypatch):
    instruction = "Create the requested Google Tasks list."
    captured = {}

    def get_tools(_agent_id, request, **_kwargs):
        captured["tool_request"] = request
        return [], []

    monkeypatch.setattr(
        orchestrator_module,
        "_get_specialist_tools",
        get_tools,
    )
    monkeypatch.setattr(
        orchestrator_module,
        "_run_specialist",
        lambda **kwargs: captured.update(kwargs) or {
            "status": "done",
            "summary": "List created.",
        },
    )
    planner = AryaPlanner(goal="Create a task list")
    step = TaskStep(
        id="step_1",
        title="Create task list",
        agent="google_cloud",
        instruction=instruction,
        acceptance_criteria=["The list exists."],
    )

    planner._execute_specialist_step(
        step,
        Blackboard(run_id="prompt-run"),
        RunContext(run_id="prompt-run", agent_id="google_cloud"),
    )

    assert captured["tool_request"] == instruction
    assert captured["request"] == instruction


def test_planner_does_not_retry_blocked_step_and_includes_blocker_in_answer(monkeypatch):
    profile = {
        "id": "google_cloud",
        "name": "Google Cloud",
        "description": "Works with Google services.",
    }
    monkeypatch.setattr(planner_module, "list_agent_profiles", lambda: [profile])
    monkeypatch.setattr(
        planner_module,
        "score_agents",
        lambda _goal, profiles: [{**candidate, "similarity": 1.0} for candidate in profiles],
    )
    model_messages = []

    class FakeModel:
        def invoke(self, messages):
            model_messages.append(messages)
            if len(model_messages) == 1:
                return MagicMock(content=json.dumps({
                    "thought": "Fetch the Google task lists.",
                    "direct_answer": None,
                    "steps": [{
                        "id": "step_1",
                        "title": "List task lists",
                        "agent": "google_cloud",
                        "instruction": "List the task lists.",
                        "dependencies": [],
                    }],
                }))
            return MagicMock(content="Authorization is required before this can be verified.")

    planner = AryaPlanner(goal="How many task lists are there?")
    planner.model = FakeModel()
    attempts = []

    def blocked_step(step, blackboard, _run_context):
        attempts.append(step.id)
        return {
            "status": "blocked",
            "summary": "Google Workspace authorization is invalid.",
            "error": "Re-authenticate Google Workspace.",
        }

    planner._execute_specialist_step = blocked_step

    answer = planner.plan_and_execute()

    assert answer == "Authorization is required before this can be verified."
    assert attempts == ["step_1"]
    assert len(model_messages) == 2
    synthesis_prompt = model_messages[1][0].content
    assert "Blocked: Re-authenticate Google Workspace." in synthesis_prompt
    assert "Evaluate failures and provide next recovery steps" not in synthesis_prompt


def test_planner_multi_step_flow(monkeypatch):
    class FakeModel:
        def __init__(self):
            self.call = 0

        def invoke(self, messages):
            self.call += 1
            if self.call == 1:
                # Plan response
                return MagicMock(content="""
                {
                  "thought": "2-step plan",
                  "direct_answer": null,
                  "steps": [
                    {
                      "id": "step_1",
                      "title": "Search file",
                      "agent": "machine",
                      "instruction": "Search for report.pdf",
                      "dependencies": []
                    },
                    {
                      "id": "step_2",
                      "title": "Analyze file",
                      "agent": "machine",
                      "instruction": "Analyze report contents",
                      "dependencies": ["step_1"]
                    }
                  ]
                }
                """)
            else:
                # Synthesis response
                return MagicMock(content="Report analyzed successfully. Found 10 items.")

    planner = AryaPlanner(goal="Find and analyze report.pdf")
    planner.model = FakeModel()

    # Mock specialist runner
    def mock_specialist(step, bb, ctx):
        bb.set_fact("file_path", "C:/data/report.pdf", source_agent="machine")
        return {"status": "done", "summary": f"Completed {step.title}"}

    planner._execute_specialist_step = mock_specialist

    answer = planner.plan_and_execute()
    assert "Report analyzed successfully" in answer
    assert planner.blackboard.get_fact("file_path") == "C:/data/report.pdf"
