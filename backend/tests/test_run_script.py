import json

import pytest

from backend.tools import run_script


def _run(code, executor=lambda _name, _args: {"status_code": 200, "message": "ok", "data": {"n": 1}}, **kwargs):
    from backend.agent.tool_gateway import _bind_script_tool_executor
    with _bind_script_tool_executor(executor):
        return run_script.run_script(code, **kwargs)


@pytest.mark.parametrize("source", [
    "import os",
    "from pathlib import Path",
    "import subprocess",
])
def test_forbidden_imports_are_rejected(source):
    with pytest.raises(ValueError, match="Forbidden script syntax"):
        _run(source)


@pytest.mark.parametrize("source", [
    "x = getattr(1, 'real')",
    "x = (1).__class__",
    "x = str.__mro__",
    "x = tool.__globals__",
    "x = environ['API_KEY']",
    "x = tool('x', value=__import__('os').environ)",
])
def test_introspection_and_environment_escape_attempts_are_rejected(source):
    with pytest.raises(ValueError, match="Forbidden"):
        _run(source)


def test_script_child_does_not_inherit_environment_variables(monkeypatch):
    from pathlib import Path

    observed = {}
    monkeypatch.setenv("ARYA_SCRIPT_TEST_SECRET", "must-not-inherit")
    original_popen = run_script.subprocess.Popen

    def capture_popen(*args, **kwargs):
        observed.update(kwargs["env"])
        observed["_argv"] = args[0]
        observed["_cwd"] = kwargs["cwd"]
        observed["_cwd_was_empty"] = not any(Path(kwargs["cwd"]).iterdir())
        return original_popen(*args, **kwargs)

    monkeypatch.setattr(run_script.subprocess, "Popen", capture_popen)
    result = _run("print('safe')")
    assert result["data"]["status"] == "completed"
    assert "ARYA_SCRIPT_TEST_SECRET" not in observed
    assert observed["_argv"][1] == "-I"
    assert observed["_cwd_was_empty"] is True


def test_infinite_loop_is_terminated_by_timeout():
    result = _run("while True:\n    pass", timeout_seconds=1)
    assert result["status_code"] == 408


def test_windows_timeout_uses_taskkill_for_process_tree(monkeypatch):
    calls = []

    class Running:
        pid = 321

        def poll(self):
            return None

        def wait(self, timeout):
            return 0

    monkeypatch.setattr(run_script.os, "name", "nt")
    monkeypatch.setattr(run_script.subprocess, "run", lambda args, **kwargs: calls.append(args))
    run_script._kill_process_tree(Running())
    assert calls == [["taskkill", "/PID", "321", "/T", "/F"]]


def test_large_output_is_saved_with_summary(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setenv("ARYA_SCRIPT_OUTPUT_DIR", str(tmp_path))
    result = _run("print('x' * 20000)")
    data = result["data"]
    saved = Path(data["output_file"])
    assert saved.parent == tmp_path
    assert saved.read_text().strip() == "x" * 20000
    assert data["output_bytes"] > run_script.SCRIPT_OUTPUT_CAP
    assert len(data["summary"]) < 700
    assert "output" not in data


def test_tool_call_cap_stops_script():
    calls = []
    result = _run(
        "for i in range(20):\n    tool('lookup', item=i)",
        max_tool_calls=3,
        executor=lambda name, args: calls.append((name, args)) or {
            "status_code": 200, "message": "ok", "data": None,
        },
    )
    assert result["data"]["status"] == "tool_call_capped"
    assert len(calls) == 3


def test_denied_tool_result_is_data_and_does_not_execute_followup_calls():
    calls = []

    def deny(name, args):
        calls.append((name, args))
        return {"status_code": 403, "message": "denied", "data": None}

    result = _run(
        "response = tool('delete_path', path='secret')\nprint(response['status_code'])",
        executor=deny,
    )
    assert result["data"]["output"].strip() == "403"
    assert calls == [("delete_path", {"path": "secret"})]


def test_script_tool_calls_use_gateway_and_each_is_audited(monkeypatch):
    import sys
    from langchain_core.tools import StructuredTool
    from backend.agent import tool_gateway
    from backend.agent import agent_profiles
    from backend.tools import features

    class LookupTool:
        name = "lookup_record"
        description = "Lookup a record"

        def invoke(self, args):
            return {"status_code": 200, "message": "found", "data": args["key"]}

    monkeypatch.setattr(agent_profiles, "get_agent_profile", lambda _agent: {"tool_names": ["lookup_record"]})
    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    monkeypatch.setitem(sys.modules, "backend.agent.agent_profiles", agent_profiles)
    monkeypatch.setattr(features, "get_langchain_tools", lambda: [LookupTool()])
    monkeypatch.setitem(sys.modules, "backend.tools.features", features)
    audited = []
    monkeypatch.setattr(tool_gateway, "log_tool_audit", lambda **kwargs: audited.append(kwargs["tool"]))
    script_tool = StructuredTool.from_function(
        func=run_script.run_script,
        name="run_script",
        description="Run restricted script",
    )
    result = tool_gateway.execute_tool(
        script_tool,
        {"code": "one = tool('lookup_record', key='a')\ntwo = tool('lookup_record', key='b')\nblocked = tool('secret_tool')\nprint(one['data'], two['data'], blocked['status_code'])"},
        tool_gateway.RunContext(agent_id="machine"),
    )
    assert result.status == "completed"
    assert "a b 403" in result.envelope["data"]["output"]
    assert audited.count("lookup_record") == 2
    assert audited.count("run_script") == 1
    assert audited.count("secret_tool") == 1


def test_gateway_denial_returns_403_data_to_script(monkeypatch):
    import sys
    from langchain_core.tools import StructuredTool
    from backend.agent import tool_gateway
    from backend.agent import agent_profiles
    from backend.tools import features

    approval_requests = []
    executed = []

    class DeleteTool:
        name = "delete_drive_files"
        description = "Delete Drive files"

        def invoke(self, _args):
            executed.append(True)
            return {"status_code": 200, "message": "deleted", "data": None}

    monkeypatch.setattr(agent_profiles, "get_agent_profile", lambda _agent: {"tool_names": ["delete_drive_files"]})
    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    monkeypatch.setitem(sys.modules, "backend.agent.agent_profiles", agent_profiles)
    monkeypatch.setattr(features, "get_langchain_tools", lambda: [DeleteTool()])
    monkeypatch.setitem(sys.modules, "backend.tools.features", features)
    monkeypatch.setattr(tool_gateway, "log_tool_audit", lambda **_kwargs: None)
    script_tool = StructuredTool.from_function(
        func=run_script.run_script,
        name="run_script",
        description="Run restricted script",
    )
    result = tool_gateway.execute_tool(
        script_tool,
        {"code": "response = tool('delete_drive_files', file_ids=['f1'], confirm=True)\nprint(response['status_code'])"},
        tool_gateway.RunContext(
            agent_id="google_cloud",
            approval_callback=lambda tool, args: approval_requests.append((tool.name, args)) or False,
        ),
    )
    assert result.status == "completed"
    assert result.envelope["data"]["output"].strip() == "403"
    assert approval_requests == [("delete_drive_files", {"file_ids": ["f1"], "confirm": True})]
    assert executed == []


def test_preloaded_standard_library_helpers():
    result = _run(
        "print(json.loads('[9]')[0], re.search('a', 'ba').group(), "
        "math.sqrt(9), datetime.date(2026, 12, 9).isoformat(), "
        "list(itertools.repeat('x', 2)), collections.Counter('aa')['a'])"
    )
    assert result["data"]["output"].strip() == "9 a 3.0 2026-12-09 ['x', 'x'] 2"


@pytest.mark.parametrize("name", ["run_script", "create_tool", "find_tools", "ask_agent"])
def test_fixed_tools_are_denied_even_for_wildcard_profile(name, monkeypatch):
    import importlib
    from types import SimpleNamespace
    from langchain_core.tools import StructuredTool
    from backend.agent import tool_gateway

    profiles = importlib.import_module("backend.agent.agent_profiles")
    features = importlib.import_module("backend.tools.features")
    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    monkeypatch.setattr(profiles, "get_agent_profile", lambda _: {"tool_names": ["*"]})
    monkeypatch.setattr(features, "get_langchain_tools", lambda: [SimpleNamespace(name=name)])
    audit = []
    monkeypatch.setattr(tool_gateway, "log_tool_audit", lambda **entry: audit.append(entry))
    script = StructuredTool.from_function(run_script.run_script)
    result = tool_gateway.execute_tool(
        script, {"code": f"print(tool({name!r})['status_code'])"}, tool_gateway.RunContext()
    )
    assert result.envelope["data"]["output"].strip() == "403"
    assert any(row["tool"] == name and row["result_status"] == "denied" for row in audit)


def test_approval_wait_of_fifteen_seconds_pauses_script_timeout(monkeypatch):
    import importlib
    import time
    from langchain_core.tools import StructuredTool
    from backend.agent import tool_gateway

    monkeypatch.setattr(run_script, "SCRIPT_PER_TOOL_TIMEOUT_SECONDS", 2)
    monkeypatch.setattr(run_script, "SCRIPT_OVERALL_TIMEOUT_SECONDS", 4)

    def delete_drive_files():
        """Fixture requiring gateway approval."""
        return {"status_code": 200, "message": "approved", "data": None}

    def approve(tool, _args):
        assert tool.name == "delete_drive_files"
        time.sleep(15)
        return True

    profiles = importlib.import_module("backend.agent.agent_profiles")
    features = importlib.import_module("backend.tools.features")
    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    monkeypatch.setattr(profiles, "get_agent_profile", lambda _: {"tool_names": ["delete_drive_files"]})
    monkeypatch.setattr(features, "get_langchain_tools", lambda: [StructuredTool.from_function(delete_drive_files)])
    monkeypatch.setattr(tool_gateway, "log_tool_audit", lambda **_: None)
    result = tool_gateway.execute_tool(
        StructuredTool.from_function(run_script.run_script),
        {"code": "print(tool('delete_drive_files')['message'])", "timeout_seconds": 2},
        tool_gateway.RunContext(approval_callback=approve),
    )
    assert result.envelope["status_code"] == 200
    assert result.envelope["data"]["output"].strip() == "approved"

def test_hung_tool_returns_408_to_script(monkeypatch):
    from threading import Event
    finished = Event()
    monkeypatch.setattr(run_script, "SCRIPT_PER_TOOL_TIMEOUT_SECONDS", 0.15)
    try:
        result = _run(
            "print(tool('hung')['status_code'])",
            executor=lambda *_: finished.wait(10),
        )
        assert result["data"]["output"].strip() == "408"
    finally:
        finished.set()


def test_overall_limit_counts_parent_tool_execution(monkeypatch):
    import time
    calls = []
    monkeypatch.setattr(run_script, "SCRIPT_OVERALL_TIMEOUT_SECONDS", 1.2)
    monkeypatch.setattr(run_script, "SCRIPT_PER_TOOL_TIMEOUT_SECONDS", 4)

    def slow(name, args):
        calls.append(name)
        time.sleep(0.7)
        return {"status_code": 200, "message": "ok", "data": None}

    result = _run("tool('slow')\ntool('slow')\ntool('never')", executor=slow)
    assert result["status_code"] == 408
    assert "overall" in result["message"]
    assert calls == ["slow", "slow"]


def test_open_known_file_is_blocked_by_ast_and_runtime(tmp_path, monkeypatch):
    path = tmp_path / "fixture.txt"
    path.write_text("test fixture contents", encoding="utf-8")
    source = f"print(open({str(path)!r}).read())"
    with pytest.raises(ValueError, match="Forbidden"):
        _run(source)
    monkeypatch.setattr(run_script, "_validate_script", lambda _: None)
    result = _run(source)
    assert result["status_code"] == 500
    assert "NameError" in result["message"]
    assert "test fixture contents" not in result["message"]

    probe = _run("print(sorted(__builtins__))")
    import ast
    names = ast.literal_eval(probe["data"]["output"])
    assert names == sorted(run_script._SAFE_BUILTINS)
    assert not set(names) & {
        "open", "eval", "exec", "compile", "input", "vars", "globals", "locals",
        "dir", "getattr", "setattr", "delattr", "__import__", "breakpoint", "memoryview",
    }
    print("Runtime builtins:", ", ".join(names))


def test_script_approval_event_and_pending_payload(monkeypatch):
    from importlib import import_module
    from langchain_core.tools import StructuredTool
    from backend.agent import tool_gateway
    from backend.agent.permissions import ApprovalBroker, Decision, DecidedBy

    def delete_drive_files(file_ids: list[str]):
        """Fixture requiring approval."""
        raise AssertionError("Denied tool must never run")

    events, pending = [], []
    broker = ApprovalBroker()
    monkeypatch.setattr(ApprovalBroker, "get_instance", lambda: broker)

    def deny(request):
        pending.extend(broker.list_pending())
        return Decision.DENY, DecidedBy.USER

    monkeypatch.setattr(broker, "await_decision", deny)
    monkeypatch.setattr(tool_gateway, "log_tool_audit", lambda **_: None)
    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    monkeypatch.setenv("TEST_ALLOW_APPROVAL_WAIT", "1")
    monkeypatch.setattr(import_module("backend.agent.agent_profiles"), "get_agent_profile",
                        lambda _: {"tool_names": ["delete_drive_files"]})
    monkeypatch.setattr(import_module("backend.tools.features"), "get_langchain_tools",
                        lambda: [StructuredTool.from_function(delete_drive_files)])
    context = tool_gateway.RunContext(
        conversation_id=12, interactive_id=34, agent_id="google_cloud",
        publish_activity_fn=lambda _, event: events.append(event),
        log_orchestration_event_fn=lambda *_: None,
        create_tool_execution_fn=lambda **_: None,
    )
    result = tool_gateway.execute_tool(
        StructuredTool.from_function(run_script.run_script),
        {"code": "print(tool('delete_drive_files', file_ids=['fixture'])['status_code'])"},
        context,
    )
    assert result.envelope["data"]["output"].strip() == "403"
    event = next(event for event in events if event["stage"] == "approval_request")
    assert event["type"] == "orchestration_event"
    assert event["status"] == "pending"
    assert event["tool_name"] == "delete_drive_files"
    assert event["command_or_args"] == {"file_ids": ["fixture"]}
    assert pending[0]["id"] == event["approval_id"]
    assert pending[0]["tool"] == event["tool_name"]
    assert pending[0]["command_or_args"] == event["command_or_args"]
