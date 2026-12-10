import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import backend.agent.orchestrator as orchestrator
import backend.agent.tool_gateway as tool_gateway
from backend.agent.blackboard import Blackboard
from backend.agent.brain_langchain.api_manager.sqlite_logger import (
    active_conversation_id,
    active_interactive_id,
)
from backend.agent.routers import (
    route_agents,
    route_tools,
    score_agents,
    score_tools,
    select_ranked_agents,
    select_ranked_tools,
)
from backend.agent.scheduler import Scheduler
from backend.agent.taskgraph import TaskGraph, TaskStep


def test_agent_router_exposes_scores_for_unselected_candidates():
    agents = [
        {"id": "self_update", "name": "Self Update", "description": "Maintains and reviews Arya code"},
        {"id": "calendar", "name": "Calendar specialist", "description": "Manages calendar events"},
    ]

    ranked = score_agents("review this code", agents)

    assert {agent["id"] for agent in ranked} == {"self_update", "calendar"}
    assert all(isinstance(agent["similarity"], float) for agent in ranked)
    assert route_agents("review this code", agents, threshold=1.1) == ranked[:2]


def test_agent_router_falls_back_to_best_two_when_no_agent_meets_threshold():
    ranked = [
        {"id": "first", "similarity": 0.21},
        {"id": "second", "similarity": 0.19},
        {"id": "third", "similarity": 0.10},
    ]

    assert select_ranked_agents(ranked, threshold=0.5) == ranked[:2]


def test_arya_prompt_maps_machine_and_self_update_roles_to_profile_ids():
    prompt = orchestrator._build_arya_system_prompt([
        {
            "id": "machine",
            "name": "Machine",
            "description": "Operates Arya's host laptop and installed applications.",
        },
        {
            "id": "self_update",
            "name": "Self Update",
            "description": "Maintains Arya's source code and tests.",
        },
    ])

    assert "Machine (agent id: machine)" in prompt
    assert "Self Update (agent id: self_update)" in prompt
    assert "Machine for host operations, Self Update for this repository" in prompt


def test_tool_router_returns_requested_maximum_when_all_tools_pass_threshold():
    tools = [
        "download_export_drive_file",
        "search_drive_files",
        "manage_tasklists",
        "list_drive_root_items",
        "read_sheet_range",
        "list_tasks",
        "manage_calendar_events",
        "send_gmail_message",
        "execute_command",
        "write_file",
    ]
    request = "Search Google Drive and download every file in a folder."

    scores = score_tools(request, tools)
    selected = route_tools(request, tools, top_k=7, score_threshold=-1.0)

    assert selected == [name for name, _score in scores[:7]]
    assert len(selected) == 7
    assert all(score >= -1.0 for name, score in scores if name in selected)


def test_tool_router_uses_threshold_and_fills_only_the_minimum():
    ranked = [("high", 0.7), ("middle", 0.35), ("low", 0.1)]

    assert select_ranked_tools(
        ranked,
        score_threshold=0.5,
        minimum=3,
        maximum=3,
    ) == ["high"]


def test_tool_router_never_pads_below_relevance_floor():
    ranked = [("download_report", 0.8), ("manage_tasklists", 0.15)]

    assert select_ranked_tools(
        ranked,
        score_threshold=0.20,
        minimum=3,
        maximum=15,
    ) == ["download_report"]


def test_tool_router_caps_threshold_matches_at_configured_maximum():
    ranked = [(f"tool_{index}", 0.5) for index in range(5)]

    assert select_ranked_tools(
        ranked,
        score_threshold=0.2,
        minimum=2,
        maximum=2,
    ) == ["tool_0", "tool_1"]


def test_default_specialist_tools_are_scoped_and_workspace_bounded(tmp_path, monkeypatch):
    from backend.agent.permissions import Decision, classify, decide

    class FakeTool:
        def __init__(self, name):
            self.name = name
            self.description = name.replace("_", " ")

        def invoke(self, _args):
            return {"success": True}

    profiles = {
        "google_cloud": {"tool_names": ["drive_download_latest", "gmail_send", "list_tasks"], "pinned_tools": []},
        "web_researcher": {"tool_names": ["web_search"], "pinned_tools": []},
        "machine": {"tool_names": ["read_file", "write_file", "list_workspace_files", "run_shell"], "pinned_tools": []},
        "self_update": {"tool_names": ["read_project_file", "write_project_file", "run_project_command"], "pinned_tools": []},
    }
    names = set(tool_gateway.FIXED_TOOLS)
    names.update(name for profile in profiles.values() for name in profile["tool_names"])
    names.update({"web_search", "write_file", "private_unassigned_tool"})
    fake_tools = [FakeTool(name) for name in sorted(names)]
    monkeypatch.setattr(orchestrator, "get_agent_profile", lambda agent_id: profiles[agent_id])
    monkeypatch.setattr(orchestrator, "get_langchain_tools", lambda: fake_tools)
    monkeypatch.setattr(
        tool_gateway,
        "score_tools",
        lambda _request, candidate_names, _descriptions: [(name, 0.9) for name in candidate_names],
    )

    for agent_id, profile in profiles.items():
        selected, _ = orchestrator._get_specialist_tools(agent_id, "do the assigned work")
        selected_names = {tool.name for tool in selected}
        assert set(tool_gateway.FIXED_TOOLS).issubset(selected_names)
        assert selected_names - set(tool_gateway.FIXED_TOOLS) <= set(profile["tool_names"])
        assert "private_unassigned_tool" not in selected_names

    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(tmp_path))
    outside_path = tmp_path.parent / "outside.txt"
    risk = classify("write_file", {"file_path": str(outside_path), "content": "blocked"})
    assert decide("write_file", {"file_path": str(outside_path)}, risk)[0] == Decision.ASK


def test_specialist_tool_router_keeps_pinned_tools_and_respects_allowlist(monkeypatch):
    tools = {
        name: SimpleNamespace(name=name)
        for name in ("pinned", "allowed", "blocked")
    }
    monkeypatch.setattr(
        tool_gateway,
        "score_tools",
        lambda _request, names, _descriptions: [(name, 0.1) for name in names],
    )

    selected, ranked = tool_gateway.filter_specialist_tools(
        agent_id="specialist",
        request="do the task",
        allowed_names=["allowed"],
        pinned_names=["pinned"],
        tools_map=tools,
        top_k=2,
        score_threshold=0.9,
        minimum_tools=2,
    )

    assert [tool.name for tool in selected] == ["pinned"]
    assert [tool["name"] for tool in ranked] == ["allowed"]


def test_tool_router_defaults_to_fifteen_tools():
    tools = [f"tool_{index}" for index in range(20)]

    assert len(route_tools("request", tools, score_threshold=-1.0)) == 15


def test_max_turn_choice_is_only_accepted_after_continuation_prompt():
    history = [
        {"role": "user", "content": "Download the folder contents"},
        {
            "role": "assistant",
            "content": "Paused at the turn limit. " + orchestrator.MAX_TURN_CHOICE_MARKER,
        },
    ]

    assert orchestrator._max_turn_choice("continue", history) == "continue"
    assert orchestrator._max_turn_choice("break", history) == "stop"
    assert orchestrator._max_turn_choice("continue", [{"role": "assistant", "content": "Done."}]) is None


def test_orchestrator_asks_user_when_specialist_reaches_turn_limit(monkeypatch):
    class FakeModel:
        def __init__(self):
            self.invocations = 0

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages):
            self.invocations += 1
            return SimpleNamespace(
                tool_calls=[{
                    "id": "call_agent_1",
                    "name": "call_agent",
                    "args": {
                        "agent_name": "google_cloud",
                        "request": "Download folder contents",
                    },
                }],
                content="",
                additional_kwargs={},
            )

    model = FakeModel()
    profile = {
        "id": "google_cloud",
        "name": "Google Cloud",
        "description": "Works with Google Drive",
        "tool_names": ["download_export_drive_file"],
        "is_built_in": True,
    }
    monkeypatch.setattr(orchestrator, "refresh_tools_registry", lambda: None)
    monkeypatch.setattr(orchestrator, "list_agent_profiles", lambda: [profile])
    ranked_profile = {**profile, "similarity": 1.0}
    monkeypatch.setattr(orchestrator, "score_agents", lambda *_args, **_kwargs: [ranked_profile])
    monkeypatch.setattr(
        orchestrator,
        "_get_specialist_tools",
        lambda *_args, **_kwargs: ([SimpleNamespace(name="download_export_drive_file")], []),
    )
    monkeypatch.setattr(
        orchestrator,
        "_run_specialist",
        lambda **_kwargs: {
            "status": "partial",
            "summary": "Reached turn limit (16).",
            "artifacts": [],
            "error": "max_turns_reached",
            "steps_used": 16,
            "max_turns": 16,
        },
    )
    monkeypatch.setattr(orchestrator, "BrainChatModel", lambda **_kwargs: model)

    answer = orchestrator._orchestrate(
        user_prompt="Download folder contents",
        agent_threshold=0.25,
        tool_top_k=15,
        max_turns=2,
        verbose=False,
        approval_callback=None,
        history=[],
    )

    assert "up to 16 specialist turns" in answer
    assert orchestrator.MAX_TURN_CHOICE_MARKER in answer
    assert model.invocations == 1


def test_tool_router_returns_all_when_fewer_than_top_k_are_available():
    tools = ["search_drive_files", "download_export_drive_file"]

    assert route_tools(
        "find a Drive folder",
        tools,
        top_k=7,
        score_threshold=1.1,
        minimum=7,
    ) == []


def test_tool_router_rejects_nonpositive_top_k():
    try:
        route_tools("request", ["tool"], top_k=0)
    except ValueError as exc:
        assert str(exc) == "maximum must be at least 1"
    else:
        raise AssertionError("Expected top_k=0 to fail")


def test_scheduler_propagates_conversation_and_interaction_context_to_workers():
    conversation_token = active_conversation_id.set(42)
    interaction_token = active_interactive_id.set(7)
    try:
        def execute_step(step, _blackboard, _run_context):
            return {
                "status": "done",
                "summary": step.id,
                "conversation_id": active_conversation_id.get(),
                "interaction_id": active_interactive_id.get(),
            }

        graph = TaskGraph([
            TaskStep(id="step_1", title="First", agent="machine", instruction="First"),
            TaskStep(id="step_2", title="Second", agent="machine", instruction="Second"),
        ])
        scheduler = Scheduler(
            task_graph=graph,
            blackboard=Blackboard(run_id="test-run"),
            executor_fn=execute_step,
            concurrency_limit=2,
        )

        result = scheduler.run()
    finally:
        active_interactive_id.reset(interaction_token)
        active_conversation_id.reset(conversation_token)

    assert {
        step_id: (step.result["conversation_id"], step.result["interaction_id"])
        for step_id, step in result.steps.items()
    } == {
        "step_1": (42, 7),
        "step_2": (42, 7),
    }


def test_scheduler_does_not_retry_or_replan_a_blocked_step():
    attempts = 0
    step = TaskStep(
        id="step_1",
        title="List task lists",
        agent="google_cloud",
        instruction="List task lists",
    )
    graph = TaskGraph([step])
    blackboard = Blackboard(run_id="blocked-run")

    def execute_step(_step, _blackboard, _run_context):
        nonlocal attempts
        attempts += 1
        return {
            "status": "blocked",
            "summary": "Google Workspace authorization is invalid.",
            "error": "Re-authenticate Google Workspace.",
        }

    result = Scheduler(graph, blackboard, execute_step).run()

    assert attempts == 1
    assert result.is_finished()
    assert not result.has_failures()
    assert step.status.value == "blocked"
    assert "Blocked: Re-authenticate Google Workspace." in blackboard.render_context_summary()


def test_specialist_requires_approval_before_executing_sensitive_tools(monkeypatch):
    class FakeModel:
        def __init__(self):
            self.turn = 0
            self.requests = []

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages):
            self.turn += 1
            self.requests.append(_messages)
            if self.turn == 1:
                return SimpleNamespace(
                    tool_calls=[{
                        "id": "call_1",
                        "name": "execute_command",
                        "args": {"command": "Remove-Item test.txt"},
                    }],
                    content="",
                )
            return SimpleNamespace(
                tool_calls=[],
                content=json.dumps({
                    "status": "blocked",
                    "summary": "Execution was denied.",
                    "artifacts": [],
                    "error": "Execution denied by policy.",
                    "steps_used": 1,
                }),
            )

    tool = SimpleNamespace(
        name="execute_command",
        invoke=Mock(return_value="command output"),
    )
    model = FakeModel()
    monkeypatch.setattr(orchestrator, "BrainChatModel", lambda **_kwargs: model)

    result = orchestrator._run_specialist(
        agent_id="machine",
        request="Run a command",
        tools=[tool],
        max_turns=2,
        verbose=False,
    )

    assert result["status"] == "blocked"
    tool.invoke.assert_not_called()


def test_specialist_returns_authentication_tool_failure_as_blocked(monkeypatch):
    class FakeModel:
        def __init__(self):
            self.turn = 0
            self.requests = []
            self.bound_tools = []

        def bind_tools(self, tools):
            self.bound_tools.append(tools)
            return self

        def invoke(self, messages):
            self.turn += 1
            self.requests.append(list(messages))
            if self.turn == 1:
                return SimpleNamespace(
                    tool_calls=[
                        {
                            "id": "call_auth",
                            "name": "search_drive_files",
                            "args": {"query": "quarterly report"},
                        },
                        {
                            "id": "call_tasks",
                            "name": "list_tasks",
                            "args": {},
                        },
                    ],
                    content="",
                )
            return SimpleNamespace(
                tool_calls=[],
                content=json.dumps({
                    "status": "blocked",
                    "summary": "Google Workspace authorization is no longer valid.",
                    "error": "Reconnect Google Workspace.",
                }),
            )

    model = FakeModel()
    auth_error = (
        "Error executing search_drive_files: Google Workspace authorization "
        "is no longer valid. Reconnect Google Workspace."
    )
    tool = SimpleNamespace(name="search_drive_files")
    monkeypatch.setattr(orchestrator, "BrainChatModel", lambda **_kwargs: model)
    monkeypatch.setattr(
        orchestrator,
        "get_agent_profile",
        lambda _agent_id: {"system_prompt": "You are the Google services specialist."},
    )
    execute_tool = Mock(
        return_value=SimpleNamespace(
            success=False,
            status="failed",
            output=auth_error,
            error=auth_error,
        )
    )
    monkeypatch.setattr(orchestrator, "execute_tool", execute_tool)

    result = orchestrator._run_specialist(
        agent_id="google_cloud",
        request="Find the quarterly report.",
        tools=[tool, SimpleNamespace(name="list_tasks")],
        max_turns=3,
        verbose=False,
    )

    assert result["status"] == "blocked"
    assert result["error"] == auth_error
    assert model.requests[0][1].content == "Find the quarterly report."
    assert model.requests[1][-2].content == auth_error
    assert "Not executed because an earlier tool call was blocked" in model.requests[1][-1].content
    execute_tool.assert_called_once()
    assert len(model.bound_tools) == 1


def test_call_orchestrator_keeps_explicit_v1(monkeypatch):
    monkeypatch.setenv("ARYA_ORCH_VERSION", "v1")

    class FakeMemoryProvider:
        def __init__(self):
            self.synced_turns = []

        def prefetch(self, _query):
            return []

        def sync_turn(self, turn):
            self.synced_turns.append(turn)

    memory_provider = FakeMemoryProvider()
    monkeypatch.setattr(
        "backend.memory.provider.get_memory_provider",
        lambda: memory_provider,
    )

    @contextmanager
    def fake_conversation_scope(**_kwargs):
        yield 321

    @contextmanager
    def fake_interactive_scope(**_kwargs):
        yield 654

    calls = []
    monkeypatch.setattr(orchestrator, "conversation_scope", fake_conversation_scope)
    monkeypatch.setattr(orchestrator, "interactive_scope", fake_interactive_scope)
    monkeypatch.setattr(orchestrator, "update_interactive", lambda **_kwargs: None)
    monkeypatch.setattr(orchestrator, "_publish_orchestration_event", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        orchestrator,
        "_orchestrate",
        lambda **kwargs: calls.append(kwargs) or "Final answer",
    )

    assert orchestrator.call_orchestrator("List my tasks", conversation_id=321) == "Final answer"
    assert len(calls) == 1
    assert calls[0]["user_prompt"] == "List my tasks"
    assert memory_provider.synced_turns[0]["assistant_answer"] == "Final answer"


def test_call_orchestrator_defaults_to_v1(monkeypatch):
    monkeypatch.delenv("ARYA_ORCH_VERSION", raising=False)

    class FakeMemoryProvider:
        def prefetch(self, _query):
            return []

        def sync_turn(self, _turn):
            return {"saved": 0}

    monkeypatch.setattr(
        "backend.memory.provider.get_memory_provider",
        lambda: FakeMemoryProvider(),
    )

    @contextmanager
    def fake_conversation_scope(**_kwargs):
        yield 321

    @contextmanager
    def fake_interactive_scope(**_kwargs):
        yield 654

    calls = []

    monkeypatch.setattr(
        orchestrator,
        "_orchestrate",
        lambda **kwargs: calls.append(("v1", kwargs)) or "V1 answer",
    )
    monkeypatch.setattr(orchestrator, "conversation_scope", fake_conversation_scope)
    monkeypatch.setattr(orchestrator, "interactive_scope", fake_interactive_scope)
    monkeypatch.setattr(orchestrator, "update_interactive", lambda **_kwargs: None)
    monkeypatch.setattr(orchestrator, "_publish_orchestration_event", lambda *_args, **_kwargs: None)

    assert orchestrator.call_orchestrator("Create a report", conversation_id=321) == "V1 answer"
    assert calls[0][0] == "v1"


def test_call_orchestrator_uses_planner_v2_when_opted_in(monkeypatch):
    monkeypatch.setenv("ARYA_ORCH_VERSION", "v2")

    class FakeMemoryProvider:
        def prefetch(self, _query):
            return []

        def sync_turn(self, _turn):
            return {"saved": 0}

    monkeypatch.setattr(
        "backend.memory.provider.get_memory_provider",
        lambda: FakeMemoryProvider(),
    )

    @contextmanager
    def fake_conversation_scope(**_kwargs):
        yield 321

    @contextmanager
    def fake_interactive_scope(**_kwargs):
        yield 654

    calls = []

    class FakePlanner:
        def __init__(self, **kwargs):
            calls.append(("init", kwargs))

        def plan_and_execute(self):
            calls.append(("execute", None))
            return "V2 answer"

    monkeypatch.setattr("backend.agent.planner.AryaPlanner", FakePlanner)
    monkeypatch.setattr(orchestrator, "conversation_scope", fake_conversation_scope)
    monkeypatch.setattr(orchestrator, "interactive_scope", fake_interactive_scope)
    monkeypatch.setattr(orchestrator, "update_interactive", lambda **_kwargs: None)
    monkeypatch.setattr(orchestrator, "_publish_orchestration_event", lambda *_args, **_kwargs: None)

    assert orchestrator.call_orchestrator(
        "Create a report",
        conversation_id=321,
        history=[{"role": "user", "content": "Remember the report format"}],
    ) == "V2 answer"
    assert calls[0][0] == "init"
    assert calls[0][1]["history"] == [{"role": "user", "content": "Remember the report format"}]
    assert calls[1] == ("execute", None)


def test_v2_continue_and_stop_use_turn_limit_checkpoint_choices(monkeypatch):
    monkeypatch.setenv("ARYA_ORCH_VERSION", "v2")
    monkeypatch.setattr(
        "backend.memory.provider.get_memory_provider",
        lambda: SimpleNamespace(prefetch=lambda _query: [], sync_turn=lambda _turn: {}),
    )

    @contextmanager
    def fake_conversation_scope(**_kwargs):
        yield 321

    @contextmanager
    def fake_interactive_scope(**_kwargs):
        yield 654

    monkeypatch.setattr(orchestrator, "conversation_scope", fake_conversation_scope)
    monkeypatch.setattr(orchestrator, "interactive_scope", fake_interactive_scope)
    monkeypatch.setattr(orchestrator, "update_interactive", lambda **_kwargs: None)
    monkeypatch.setattr(orchestrator, "_publish_orchestration_event", lambda *_args, **_kwargs: None)

    history = [
        {"role": "assistant", "content": "Paused at the turn limit." + orchestrator.MAX_TURN_CHOICE_MARKER},
    ]
    stop_answer = orchestrator.call_orchestrator(
        "stop",
        conversation_id=321,
        history=history,
    )
    assert "Stopped as requested" in stop_answer

    checkpoint = {
        "run_id": "run-v2",
        "step_id": "step-v2",
        "agent_id": "machine",
        "request": "Continue the report",
        "status": "paused",
        "state": {"pending_tool_calls": [], "messages": []},
    }
    monkeypatch.setattr(
        orchestrator,
        "load_latest_resumable_conversation_checkpoint",
        lambda _conversation_id: checkpoint,
    )
    monkeypatch.setattr(
        orchestrator,
        "_get_specialist_tools",
        lambda *_args, **_kwargs: ([SimpleNamespace(name="write_file")], []),
    )
    resumed = {}
    monkeypatch.setattr(
        orchestrator,
        "_run_specialist",
        lambda **kwargs: resumed.update(kwargs) or {
            "status": "done",
            "summary": "Report continued",
            "artifacts": [],
            "error": None,
        },
    )

    continue_answer = orchestrator.call_orchestrator(
        "continue",
        conversation_id=321,
        history=history,
    )
    assert "Report continued" in continue_answer
    assert resumed["resume_checkpoint"] is checkpoint


def test_orchestrator_publishes_live_routing_and_brain_events(monkeypatch):
    class FakeModel:
        def __init__(self):
            self.turn = 0
            self.requests = []

        def bind_tools(self, _tools):
            return self

        def invoke(self, messages):
            self.turn += 1
            self.requests.append(list(messages))
            if self.turn == 1:
                return SimpleNamespace(
                    tool_calls=[{
                        "id": "call_1",
                        "name": "call_agent",
                        "args": {"agent_name": "machine", "request": "Review this code"},
                    }],
                    content="",
                    additional_kwargs={"provider": "test-provider", "model": "test-model", "total_attempts": 1},
                )
            return SimpleNamespace(
                tool_calls=[],
                content="Review complete.",
                additional_kwargs={"provider": "test-provider", "model": "test-model", "total_attempts": 1},
            )

    events = []
    saved_events = []
    monkeypatch.setattr(orchestrator, "publish_activity", lambda _id, event: events.append(event))
    monkeypatch.setattr(
        orchestrator,
        "log_orchestration_event",
        lambda conversation_id, interaction_id, event: saved_events.append(
            (conversation_id, interaction_id, event)
        ),
    )
    monkeypatch.setattr(orchestrator, "refresh_tools_registry", lambda: None)
    monkeypatch.setattr(
        orchestrator,
        "list_agent_profiles",
        lambda: [{
            "id": "machine",
            "name": "Code specialist",
            "description": "Reviews and writes code",
            "tool_names": [],
            "is_built_in": False,
        }],
    )
    monkeypatch.setattr(
        orchestrator,
        "select_ranked_agents",
        lambda *_args, **_kwargs: [{
            "id": "machine",
            "name": "Code specialist",
            "description": "Reviews and writes code",
            "similarity": 0.82,
            "tool_names": [],
        }],
    )
    monkeypatch.setattr(orchestrator, "get_agent_profile", lambda _agent_id: {})
    monkeypatch.setattr(
        orchestrator,
        "_get_specialist_tools",
        lambda *_args, **_kwargs: (
            [SimpleNamespace(name="search_drive_files")],
            [
                {"name": "search_drive_files", "similarity": 0.73},
                {"name": "list_drive_root_items", "similarity": 0.28},
            ],
        ),
    )
    monkeypatch.setattr(
        orchestrator,
        "_run_specialist",
        lambda **kwargs: (
            specialist_requests.append(kwargs["request"])
            or {
                "status": "done",
                "summary": "Review complete.",
                "steps_used": 0,
            }
        ),
    )
    specialist_requests = []
    model_instances = []

    def create_model(**_kwargs):
        model = FakeModel()
        model_instances.append(model)
        return model

    monkeypatch.setattr(orchestrator, "BrainChatModel", create_model)

    conversation_token = orchestrator.active_conversation_id.set(321)
    interaction_token = orchestrator.active_interactive_id.set(654)
    history = [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hello! How can I help?"},
    ]
    try:
        answer = orchestrator._orchestrate(
            user_prompt="Review this code",
            agent_threshold=0.25,
            tool_top_k=7,
            max_turns=3,
            verbose=False,
            approval_callback=None,
            history=history,
        )
    finally:
        orchestrator.active_interactive_id.reset(interaction_token)
        orchestrator.active_conversation_id.reset(conversation_token)

    assert answer == "Review complete."
    assert len(model_instances) == 1
    assert model_instances[0].turn == 2
    assert [message.content for message in model_instances[0].requests[0][1:]] == [
        "Hello",
        "Hello! How can I help?",
        "Review this code",
    ]
    final_messages = model_instances[0].requests[1]
    assert "## Final answer phase" in final_messages[0].content
    assert [message.content for message in final_messages[1:4]] == [
        "Hello",
        "Hello! How can I help?",
        "Review this code",
    ]
    assert final_messages[4].tool_calls[0]["name"] == "call_agent"
    assert final_messages[4].tool_calls[0]["args"] == {
        "agent_name": "machine",
        "request": "Review this code",
    }
    assert final_messages[5].name == "call_agent"
    assert json.loads(final_messages[5].content) == {
        "status": "done",
        "summary": "Review complete.",
        "steps_used": 0,
    }
    assert specialist_requests == ["Review this code"]
    assert all(event["type"] == "orchestration_event" for event in events)
    assert all(event["interaction_id"] == 654 for event in events)
    assert [entry[2]["event_id"] for entry in saved_events] == [event["event_id"] for event in events]
    assert all(entry[:2] == (321, 654) for entry in saved_events)
    assert any(event["stage"] == "agent_router" and event["selected_agents"][0]["id"] == "machine" for event in events)
    coordinator_brain_events = [
        event for event in events
        if event["stage"] == "brain_call" and event.get("actor") == "Arya"
    ]
    assert [
        (event["phase"], event["status"])
        for event in coordinator_brain_events
    ] == [
        ("delegation", "started"),
        ("delegation", "completed"),
        ("final_answer", "started"),
        ("final_answer", "completed"),
    ]
    handoff_completed = next(
        event for event in events
        if event["stage"] == "agent_call" and event["status"] == "completed"
    )
    router_event = next(event for event in events if event["stage"] == "agent_router")
    assert router_event["candidates"][0]["id"] == "machine"
    assert isinstance(router_event["candidates"][0]["similarity"], float)
    tool_router_started = next(
        event for event in events
        if event["stage"] == "tool_router" and event["status"] == "started"
    )
    assert tool_router_started["top_k"] == 7
    tool_router_completed = next(
        event for event in events
        if event["stage"] == "tool_router" and event["status"] == "completed"
    )
    assert events.index(tool_router_started) < events.index(tool_router_completed)
    assert events.index(handoff_completed) < events.index(tool_router_started)
    assert tool_router_completed["ranked_tools"] == [
        {"name": "search_drive_files", "similarity": 0.73},
        {"name": "list_drive_root_items", "similarity": 0.28},
    ]
    assert any(
        event["stage"] == "arya_message"
        and event["recipient"] == "machine"
        and event["message"] == "Review this code"
        for event in events
    )
    assert any(
        event["stage"] == "arya_message"
        and event["recipient"] == "You"
        and event.get("message") == "Review complete."
        for event in events
    )
    assert any(
        event["stage"] == "specialist_report"
        and event["status"] == "completed"
        and event["sender"] == "machine"
        and event["recipient"] == "Arya"
        and event.get("message") == "Review complete."
        for event in events
    )
    specialist_completed = next(
        event for event in events
        if event["stage"] == "specialist" and event["status"] == "completed"
    )
    specialist_report = next(
        event for event in events
        if event["stage"] == "specialist_report" and event["status"] == "completed"
    )
    final_answer = next(
        event for event in events
        if event["stage"] == "arya_message"
        and event.get("message") == "Review complete."
    )
    assert events.index(specialist_completed) < events.index(specialist_report) < events.index(final_answer)
    assert any(event["stage"] == "specialist" and event["status"] == "completed" for event in events)
    assert any(
        event["stage"] == "brain_call"
        and event["status"] == "completed"
        and event["provider"] == "test-provider"
        for event in events
    )


def test_specialist_logs_and_publishes_tool_execution(monkeypatch):
    class FakeModel:
        def __init__(self):
            self.turn = 0
            self.requests = []

        def bind_tools(self, _tools):
            return self

        def invoke(self, messages):
            self.turn += 1
            self.requests.append(messages)
            if self.turn == 1:
                return SimpleNamespace(
                    tool_calls=[{
                        "id": "call_1",
                        "name": "read_file",
                        "args": {"path": "notes.txt"},
                    }],
                    content="",
                )
            return SimpleNamespace(
                tool_calls=[],
                content=json.dumps({"status": "done", "summary": "Read notes"}),
            )

    events = []
    tool = SimpleNamespace(name="read_file", invoke=Mock(return_value="file contents"))
    create_execution = Mock(return_value=91)
    update_execution = Mock()
    model = FakeModel()
    monkeypatch.setattr(orchestrator, "BrainChatModel", lambda **_kwargs: model)
    monkeypatch.setattr(orchestrator, "create_tool_execution", create_execution)
    monkeypatch.setattr(orchestrator, "update_tool_execution", update_execution)
    monkeypatch.setattr(orchestrator, "publish_activity", lambda _id, event: events.append(event))

    conversation_token = orchestrator.active_conversation_id.set(321)
    interaction_token = orchestrator.active_interactive_id.set(654)
    try:
        result = orchestrator._run_specialist(
            agent_id="researcher",
            request="Read notes.txt",
            tools=[tool],
            max_turns=2,
            verbose=False,
        )
    finally:
        orchestrator.active_interactive_id.reset(interaction_token)
        orchestrator.active_conversation_id.reset(conversation_token)

    assert result["status"] == "done"
    assert model.requests[0][1].content == "Read notes.txt"
    tool.invoke.assert_called_once_with({"path": "notes.txt"})
    assert create_execution.call_args.kwargs["conversation_id"] == 321
    assert create_execution.call_args.kwargs["interaction_id"] == 654
    update_execution.assert_called_once()
    assert update_execution.call_args.args[:2] == (91, "Success")
    assert any(event["stage"] == "tool" and event["status"] == "started" for event in events)
    assert any(event["stage"] == "tool" and event["status"] == "completed" for event in events)
