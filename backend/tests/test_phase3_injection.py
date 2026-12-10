"""Tests for Phase 3: FIXED_TOOLS, find_tools profile scoping, and create_tool disabled-by-default."""

from backend.agent.tool_gateway import FIXED_TOOLS, filter_specialist_tools
from backend.agent.permissions import Decision, RiskLevel, classify, decide, set_trust_mode, TrustMode
from backend.tools.find_tools import find_tools


def test_find_tools_scoped_to_profile():
    res = find_tools("playlist", agent_id="music")
    assert res["status_code"] == 200
    names = {item["name"] for item in res["data"]}
    assert "music_create_playlist" in names
    assert "browser_open" not in names

    res_browser = find_tools("playlist", agent_id="browser")
    assert res_browser["status_code"] == 200
    assert res_browser["data"] == []


def test_filter_specialist_tools_injects_fixed_tools():
    class DummyTool:
        def __init__(self, name, description=""):
            self.name = name
            self.description = description

    tools_map = {name: DummyTool(name, name) for name in FIXED_TOOLS}
    tools_map["music_list_songs"] = DummyTool("music_list_songs", "List songs")
    selected, _ = filter_specialist_tools(
        agent_id="music",
        request="list my songs",
        allowed_names=["music_list_songs"],
        pinned_names=[],
        tools_map=tools_map,
    )
    selected_names = {t.name for t in selected}
    for fixed in FIXED_TOOLS:
        assert fixed in selected_names
    assert "music_list_songs" in selected_names


def test_every_profile_receives_fixed_tools():
    from backend.agent.agent_profiles import list_agent_profiles

    class DummyTool:
        def __init__(self, name):
            self.name = name
            self.description = name

    tools_map = {name: DummyTool(name) for name in FIXED_TOOLS}
    tools_map["ordinary_tool"] = DummyTool("ordinary_tool")
    for profile in list_agent_profiles():
        selected, _ = filter_specialist_tools(
            agent_id=profile["id"],
            request="ordinary task",
            allowed_names=profile.get("tool_names") or [],
            pinned_names=profile.get("pinned_tools") or [],
            tools_map=tools_map,
            top_k=20,
        )
        assert set(FIXED_TOOLS).issubset({tool.name for tool in selected}), profile["id"]


def test_web_researcher_cannot_discover_delete_path(monkeypatch):
    from backend.agent import agent_profiles
    from backend.tools import find_tools as find_tools_module

    profile = {"tool_names": ["browser_search", "browser_open"]}
    monkeypatch.setattr(agent_profiles, "get_agent_profile", lambda agent_id: profile if agent_id == "web_researcher" else None)
    monkeypatch.setattr(find_tools_module, "load_registry", lambda force=False: {"tools": {
        "delete_path": {"status": "valid", "description": "Delete a path"},
        "browser_search": {"status": "valid", "description": "Search the web"},
    }})
    result = find_tools("delete", agent_id="web_researcher")
    assert result["status_code"] == 200
    assert result["data"] == []


def test_create_tool_requires_approval_in_auto_safe():
    from backend.agent.tool_gateway import RunContext, execute_tool

    set_trust_mode(TrustMode.AUTO_SAFE)
    risk = classify("create_tool", {"file_name": "generated.py", "content": "def run(): pass"})
    assert risk.level == RiskLevel.HIGH
    assert decide("create_tool", {}, risk)[0] == Decision.ASK

    approvals = []
    class CreateTool:
        name = "create_tool"
        def invoke(self, args):
            raise AssertionError("tool must not run before approval")
    result = execute_tool(
        CreateTool(), {}, RunContext(agent_id="machine", approval_callback=lambda *_: approvals.append(True) or False)
    )
    assert result.status == "denied"
    assert approvals == [True]


def test_new_tool_output_is_disabled(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from backend.tools import features

    disabled = []
    monkeypatch.setattr(features, "TOOLS_DIR", tmp_path)
    monkeypatch.setattr(features, "refresh_tools_registry", lambda: {})
    monkeypatch.setattr(features, "_load_module", lambda *_args: SimpleNamespace(new_action=lambda: None))
    monkeypatch.setattr(features, "update_tool_enabled", lambda name, enabled: disabled.append((name, enabled)))
    result = features.create_tool("new_action.py", "def new_action():\n    return 'ok'\n")
    assert result["success"] is True
    assert disabled == [("new_action", False)]


def test_find_tools_matches_become_callable_for_task(monkeypatch):
    from backend.agent import orchestrator

    class CallableTool:
        name = "profile_tool"

        def invoke(self, args):
            return {"status_code": 200, "message": "called", "data": args}

    candidate = CallableTool()
    monkeypatch.setattr(orchestrator, "get_langchain_tools", lambda: [candidate])
    task_tools = []
    added = orchestrator._unlock_task_tools(
        task_tools, [{"name": "profile_tool", "description": "allowed tool"}]
    )
    assert added == [candidate]
    assert task_tools[0].invoke({"value": 7})["data"] == {"value": 7}


def test_self_update_ask_agent_keeps_machine_gateway_approval(monkeypatch):
    from backend.agent.tool_gateway import RunContext, execute_tool
    from backend.tools import peer_tools

    executed = []

    class DeleteTool:
        name = "delete_path"

        def invoke(self, args):
            executed.append(args)
            return "deleted"

    machine_delete = DeleteTool()
    monkeypatch.setattr(peer_tools, "MAX_PEER_DEPTH", 2)
    monkeypatch.setattr(peer_tools, "_active_peer_stack", [])
    monkeypatch.setattr(peer_tools, "_publish_orchestration_event", lambda *a, **k: None, raising=False)
    from backend.agent import orchestrator
    from backend.agent import agent_profiles
    monkeypatch.setattr(agent_profiles, "get_agent_profile", lambda agent: {"id": agent, "tool_names": ["delete_path"]})
    monkeypatch.setattr(orchestrator, "_get_specialist_tools", lambda agent, request: ([machine_delete], []))
    monkeypatch.setattr(orchestrator, "_publish_orchestration_event", lambda *a, **k: None)

    def run_machine(*, agent_id, request, tools, **kwargs):
        assert agent_id == "machine"
        assert kwargs.get("approval_callback") is None
        result = execute_tool(tools[0], {"path": "C:/sensitive.txt"}, RunContext(agent_id=agent_id))
        return {"status": result.status, "summary": "gateway result"}

    monkeypatch.setattr(orchestrator, "_run_specialist", run_machine)
    result = peer_tools.ask_agent("machine", "remove the file")
    assert result["status"] == "denied"
    assert executed == []


def test_specialist_retries_only_failed_items_and_does_not_finish_on_207(monkeypatch):
    from langchain_core.messages import AIMessage
    from backend.agent import orchestrator
    from backend.tools.envelope import make_envelope

    calls = []

    class BatchTool:
        name = "fake_batch"

        def invoke(self, args):
            calls.append(args["ids"])
            if len(calls) == 1:
                return make_envelope(207, "4 completed, 1 failed", {
                    "ok": ["1", "2", "3", "4"],
                    "failed": [{"id": "5", "reason": "temporary"}],
                })
            return make_envelope(200, "retried", {"ok": args["ids"]})

    class UnrelatedTool:
        name = "unrelated_success"

        def invoke(self, _args):
            return make_envelope(200, "unrelated operation completed")

    class Model:
        def __init__(self, **_kwargs):
            self.responses = [
                AIMessage(content="", tool_calls=[{"name": "fake_batch", "args": {"ids": ["1", "2", "3", "4", "5"]}, "id": "call1", "type": "tool_call"}]),
                AIMessage(content="", tool_calls=[{"name": "fake_batch", "args": {"ids": ["5"]}, "id": "call2", "type": "tool_call"}]),
                AIMessage(content='{"status":"done","summary":"all complete","artifacts":[],"error":null,"steps_used":2}'),
                AIMessage(content="", tool_calls=[{"name": "unrelated_success", "args": {}, "id": "call3", "type": "tool_call"}]),
            ]

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages):
            return self.responses.pop(0)

    class Manager:
        def __init__(self, _model):
            pass

        def prepare(self, messages, _tools=None):
            return messages

        def record_usage(self, _response):
            pass

    monkeypatch.setattr(orchestrator, "BrainChatModel", Model)
    monkeypatch.setattr(orchestrator, "ContextManager", Manager)
    monkeypatch.setattr(orchestrator, "get_agent_profile", lambda _agent: {"system_prompt": "test"})
    result = orchestrator._run_specialist("machine", "download 5", [BatchTool()], verbose=False)
    assert result["status"] == "done"
    assert calls == [["1", "2", "3", "4", "5"], ["5"]]

    class NoRetryModel(Model):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.responses = [self.responses[0], self.responses[3], self.responses[2]]

    calls.clear()
    monkeypatch.setattr(orchestrator, "BrainChatModel", NoRetryModel)
    partial = orchestrator._run_specialist(
        "machine", "download 5", [BatchTool(), UnrelatedTool()], verbose=False
    )
    assert partial["status"] == "partial"
    assert "unresolved batch failures remain" in partial["summary"]
    assert calls == [["1", "2", "3", "4", "5"]]
