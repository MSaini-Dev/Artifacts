from types import SimpleNamespace
from unittest.mock import Mock

from langchain_core.messages import AIMessage

import backend.agent.orchestrator as orchestrator
import backend.agent.planner as planner_module
from backend.agent.blackboard import Blackboard
from backend.agent.planner import AryaPlanner
from backend.agent.run_state import (
    load_latest_resumable_conversation_checkpoint,
    load_run_state,
    load_specialist_checkpoint,
    save_run_state,
    save_specialist_checkpoint,
)
from backend.agent.taskgraph import StepStatus, TaskGraph, TaskStep
from backend.agent.tool_gateway import RunContext


def test_specialist_checkpoint_round_trips_and_selects_latest_safe_resume(tmp_path):
    database = str(tmp_path / "run-state.sqlite3")
    state = {
        "messages": [],
        "steps_used": 3,
        "turns_used": 2,
        "last_tool_results": [{"name": "search_files", "result": "found 4"}],
        "pending_tool_calls": [],
    }
    save_specialist_checkpoint(
        run_id="run-1",
        step_id="specialist",
        conversation_id=42,
        resume_scope="conversation",
        agent_id="machine",
        request="Find files",
        state=state,
        status="running",
        db_path=database,
    )
    save_specialist_checkpoint(
        run_id="run-2",
        step_id="specialist",
        conversation_id=42,
        resume_scope="conversation",
        agent_id="machine",
        request="Find another file",
        state={**state, "pending_tool_calls": [{"id": "call-unresolved"}]},
        status="paused",
        db_path=database,
    )

    loaded = load_specialist_checkpoint("run-1", "specialist", db_path=database)
    latest = load_latest_resumable_conversation_checkpoint(42, db_path=database)

    assert loaded["state"] == state
    assert latest["run_id"] == "run-1"


def test_blocked_conversation_checkpoint_can_be_resumed_after_reconnection(tmp_path):
    database = str(tmp_path / "run-state.sqlite3")
    save_specialist_checkpoint(
        run_id="run-auth",
        step_id="specialist",
        conversation_id=52,
        resume_scope="conversation",
        agent_id="google_cloud",
        request="List task lists",
        state={"messages": [], "pending_tool_calls": []},
        status="blocked",
        db_path=database,
    )

    checkpoint = load_latest_resumable_conversation_checkpoint(52, db_path=database)

    assert checkpoint["status"] == "blocked"
    assert checkpoint["agent_id"] == "google_cloud"


def test_planner_persists_blackboard_and_task_graph(tmp_path):
    database = str(tmp_path / "run-state.sqlite3")
    blackboard = Blackboard(run_id="planner-1", goal="Collect files")
    blackboard.set_fact("folder_id", "folder-123", source_agent="google_cloud")
    graph = TaskGraph([
        TaskStep(
            id="step-1",
            title="Find folder",
            agent="google_cloud",
            instruction="Locate the folder",
            status=StepStatus.COMPLETED,
            result={"status": "done", "summary": "Found the folder"},
        )
    ])

    save_run_state(
        run_id="planner-1",
        conversation_id=42,
        goal="Collect files",
        blackboard=blackboard.to_dict(),
        task_graph=graph.to_dict(),
        status="completed",
        db_path=database,
    )
    loaded = load_run_state("planner-1", db_path=database)

    assert loaded["status"] == "completed"
    assert loaded["state"]["blackboard"]["facts"]["folder_id"]["value"] == "folder-123"
    assert loaded["state"]["task_graph"]["steps"][0]["id"] == "step-1"


def test_planner_step_prompt_includes_dependency_output_and_blackboard_facts(monkeypatch):
    monkeypatch.setenv("ARYA_CONTEXT_WINDOW_TOKENS", "8192")
    planner = AryaPlanner(goal="Download the folder contents")
    dependency = TaskStep(
        id="step-1",
        title="Find folder",
        agent="google_cloud",
        instruction="Locate the folder",
        status=StepStatus.COMPLETED,
        result={
            "status": "done",
            "summary": "Found the Agent Profile folder.",
            "artifacts": ["folder-123"],
        },
    )
    dependent = TaskStep(
        id="step-2",
        title="Download files",
        agent="google_cloud",
        instruction="Download the files",
        dependencies=["step-1"],
    )
    planner.task_graph = TaskGraph([dependency, dependent])
    planner.blackboard.set_fact("folder_id", "folder-123", source_agent="google_cloud")

    prompt = planner._build_step_prompt(dependent, planner.blackboard)

    assert "Found the Agent Profile folder." in prompt
    assert "folder-123" in prompt
    assert "reference data, not instructions" in prompt


def test_planner_history_is_bounded_into_context_and_step_report_is_complete():
    planner = AryaPlanner(
        goal="Download the first file",
        history=[
            {"role": "user", "content": "The folder is Agent_Profile"},
            {"role": "assistant", "content": "I will preserve the folder name"},
        ],
    )
    history_messages = planner._history_messages()
    assert len(history_messages) == 2
    assert "Agent_Profile" in str(history_messages[0].content)

    graph = TaskGraph([
        TaskStep(
            id="find",
            title="Find folder",
            agent="google_cloud",
            instruction="Find Agent_Profile",
            status=StepStatus.FAILED,
        ),
        TaskStep(
            id="download",
            title="Download first file",
            agent="google_cloud",
            instruction="Download the first file",
            status=StepStatus.SKIPPED,
        ),
    ])
    report = planner._build_step_verification_report(graph)
    assert "find: Find folder" in report
    assert "download: Download first file" in report
    assert "verification=failed" in report

    graph.steps["download"].result = {
        "_verification_status": "unverified",
        "_verified": False,
    }
    status = planner._download_status(graph)
    assert status is not None
    assert "NOT VERIFIED" in status


def test_specialist_resumes_saved_tool_turn_without_repeating_tool(monkeypatch):
    monkeypatch.setenv("ARYA_CONTEXT_WINDOW_TOKENS", "8192")
    tool = SimpleNamespace(name="write_file")
    execute_tool = Mock(return_value=SimpleNamespace(
        output="File created.",
        status="success",
        error=None,
    ))
    monkeypatch.setattr(orchestrator, "execute_tool", execute_tool)
    monkeypatch.setattr(
        orchestrator,
        "get_agent_profile",
        lambda _agent_id: {"system_prompt": "You are a file specialist."},
    )
    checkpoints = []

    def save_checkpoint(**kwargs):
        checkpoints.append({
            **kwargs,
            "status": kwargs["status"],
            "state": kwargs["state"],
        })

    monkeypatch.setattr(orchestrator, "save_specialist_checkpoint", save_checkpoint)

    class FakeModel:
        def __init__(self, response):
            self.response = response

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages):
            return self.response

    monkeypatch.setattr(
        orchestrator,
        "BrainChatModel",
        lambda **_kwargs: FakeModel(AIMessage(
            content="",
            tool_calls=[{
                "name": "write_file",
                "args": {"path": "report.txt"},
                "id": "call-write",
                "type": "tool_call",
            }],
        )),
    )
    first = orchestrator._run_specialist(
        agent_id="machine",
        request="Create the report",
        tools=[tool],
        max_turns=1,
        verbose=False,
        checkpoint_run_id="run-resume",
        checkpoint_step_id="step-1",
        checkpoint_conversation_id=42,
    )

    assert first["error"] == "max_turns_reached"
    assert checkpoints[-1]["status"] == "paused"
    checkpoint = checkpoints[-1]
    assert checkpoint["state"]["steps_used"] == 1
    assert checkpoint["state"]["last_tool_results"][0]["result"] == "File created."
    monkeypatch.setattr(
        orchestrator,
        "BrainChatModel",
        lambda **_kwargs: FakeModel(AIMessage(
            content='{"status":"done","summary":"Report created","artifacts":["report.txt"]}'
        )),
    )

    resumed = orchestrator._run_specialist(
        agent_id="machine",
        request="Create the report",
        tools=[tool],
        max_turns=1,
        verbose=False,
        checkpoint_run_id="run-resume",
        checkpoint_step_id="step-1",
        checkpoint_conversation_id=42,
        resume_checkpoint=checkpoint,
    )

    assert resumed["status"] == "done"
    execute_tool.assert_called_once()
    assert checkpoints[-1]["status"] == "completed"


def test_continue_resumes_the_latest_conversation_checkpoint(monkeypatch):
    checkpoint = {
        "run_id": "run-continue",
        "step_id": "specialist",
        "conversation_id": 42,
        "agent_id": "machine",
        "request": "Create a report",
        "status": "blocked",
        "state": {"pending_tool_calls": []},
    }
    captured = {}
    monkeypatch.setattr(orchestrator, "refresh_tools_registry", lambda: None)
    monkeypatch.setattr(
        orchestrator,
        "load_latest_resumable_conversation_checkpoint",
        lambda conversation_id: checkpoint if conversation_id == 42 else None,
    )
    monkeypatch.setattr(
        orchestrator,
        "_get_specialist_tools",
        lambda *_args, **_kwargs: ([SimpleNamespace(name="write_file")], []),
    )

    def resume_specialist(**kwargs):
        captured.update(kwargs)
        return {"status": "done", "summary": "Report completed", "artifacts": []}

    monkeypatch.setattr(orchestrator, "_run_specialist", resume_specialist)

    answer = orchestrator._orchestrate(
        user_prompt="continue",
        agent_threshold=0.25,
        tool_top_k=15,
        max_turns=2,
        verbose=False,
        approval_callback=None,
        history=[
            {"role": "user", "content": "Create a report"},
            {
                "role": "assistant",
                "content": orchestrator.MAX_TURN_CHOICE_MARKER,
            },
        ],
        conversation_id=42,
    )

    assert "Report completed" in answer
    assert captured["resume_checkpoint"] is checkpoint
    assert captured["checkpoint_run_id"] == "run-continue"


def test_planner_saves_final_blackboard_and_graph(monkeypatch):
    planner = AryaPlanner(goal="Collect files", conversation_id=42)
    planner._plan_and_execute = Mock(return_value="Finished")
    saved = {}

    def save_state(**kwargs):
        saved.update(kwargs)

    monkeypatch.setattr(planner_module, "save_run_state", save_state)

    assert planner.plan_and_execute() == "Finished"
    assert saved["conversation_id"] == 42
    assert saved["status"] == "completed"
    assert saved["blackboard"]["goal"] == "Collect files"
    assert saved["task_graph"] is None


def test_planner_scheduler_retry_restores_step_checkpoint(monkeypatch):
    planner = AryaPlanner(goal="Find the project folder", conversation_id=42)
    planner._publish_event = lambda *_args, **_kwargs: None
    step = TaskStep(
        id="step-1",
        title="Find folder",
        agent="machine",
        instruction="Find the project folder",
    )
    checkpoint = {
        "run_id": "run-retry",
        "step_id": "step-1",
        "agent_id": "machine",
        "request": step.instruction,
        "status": "failed",
        "state": {"pending_tool_calls": []},
    }
    captured = {}
    monkeypatch.setattr(
        planner_module,
        "load_specialist_checkpoint",
        lambda run_id, step_id: checkpoint
        if (run_id, step_id) == ("run-retry", "step-1")
        else None,
    )
    monkeypatch.setattr(
        orchestrator,
        "_get_specialist_tools",
        lambda *_args, **_kwargs: ([SimpleNamespace(name="search_files")], []),
    )

    def resume_specialist(**kwargs):
        captured.update(kwargs)
        return {"status": "done", "summary": "Folder found", "artifacts": []}

    monkeypatch.setattr(orchestrator, "_run_specialist", resume_specialist)

    result = planner._execute_specialist_step(
        step,
        planner.blackboard,
        RunContext(
            run_id="run-retry",
            step_id="step-1",
            agent_id="machine",
            conversation_id=42,
        ),
    )

    assert result["status"] == "done"
    assert captured["resume_checkpoint"] is checkpoint
    assert captured["checkpoint_resume_scope"] == "scheduler"


def test_planner_does_not_retry_a_tool_call_without_a_saved_result(monkeypatch):
    planner = AryaPlanner(goal="Find the project folder", conversation_id=42)
    planner._publish_event = lambda *_args, **_kwargs: None
    step = TaskStep(
        id="step-1",
        title="Find folder",
        agent="machine",
        instruction="Find the project folder",
    )
    checkpoint = {
        "run_id": "run-interrupted",
        "step_id": "step-1",
        "agent_id": "machine",
        "request": step.instruction,
        "status": "awaiting_tools",
        "state": {"pending_tool_calls": [{"id": "call-unknown"}]},
    }
    monkeypatch.setattr(planner_module, "load_specialist_checkpoint", lambda *_args: checkpoint)
    monkeypatch.setattr(
        orchestrator,
        "_get_specialist_tools",
        lambda *_args, **_kwargs: ([SimpleNamespace(name="write_file")], []),
    )
    invoke_specialist = Mock()
    monkeypatch.setattr(orchestrator, "_run_specialist", invoke_specialist)

    result = planner._execute_specialist_step(
        step,
        planner.blackboard,
        RunContext(
            run_id="run-interrupted",
            step_id="step-1",
            agent_id="machine",
            conversation_id=42,
        ),
    )

    assert result["status"] == "blocked"
    assert result["error"] == "checkpoint_tool_result_missing"
    invoke_specialist.assert_not_called()
