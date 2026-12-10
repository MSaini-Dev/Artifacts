"""Scripted fake-LLM replay for the 19-file Drive download protocol."""

import json


class ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0
        self.estimated_tokens = 0

    def invoke(self, prompt):
        self.calls += 1
        reply = self.replies.pop(0)
        # Approximate provider token accounting for this deterministic harness.
        self.estimated_tokens += max(1, (len(json.dumps(prompt, default=str)) + len(json.dumps(reply)) + 3) // 4)
        return reply


def _replay(task_steps):
    model = ScriptedLLM([{"step": step} for step in task_steps])
    for step in task_steps:
        model.invoke({"task": "find Agent_Profile and download everything", "step": step})
    return model.calls, model.estimated_tokens


def test_19_file_download_scripted_baseline_and_phase4_call_counts():
    files = [f"file-{index:02d}" for index in range(1, 20)]
    baseline_steps = ["coordinator", "drive_find", "list_folder"] + [f"download:{item}" for item in files] + ["summary"]
    phase4_steps = ["coordinator", "drive_find", "list_folder", "drive_download", "summary"]
    baseline_calls, baseline_tokens = _replay(baseline_steps)
    phase4_calls, phase4_tokens = _replay(phase4_steps)

    assert baseline_calls == 23
    assert phase4_calls == 5
    assert baseline_tokens > 0 and phase4_tokens > 0
    print({
        "task": "find Agent_Profile and download 19 files",
        "baseline_fake_llm_calls": baseline_calls,
        "phase4_fake_llm_calls": phase4_calls,
        "baseline_tokens_estimated": baseline_tokens,
        "phase4_tokens_estimated": phase4_tokens,
        "token_method": "serialized prompt and reply characters divided by four",
    })


def test_phase6_scripted_agent_profile_download(monkeypatch):
    from langchain_core.tools import StructuredTool
    from backend.agent.agent_profiles import DEFAULT_GOOGLE_CLOUD_SYSTEM_PROMPT
    from backend.agent.orchestrator import SPECIALIST_RESULT_RULES, _script_tool_stubs
    from backend.agent.tool_gateway import _bind_script_tool_executor
    from backend.tools.run_script import run_script

    files = [f"file-{i:02d}" for i in range(1, 20)]
    calls = []

    def drive_find(query="", folder_id=""):
        """Find Drive files or enumerate folder children."""

    def drive_download(file_ids: list[str], destination_dir: str):
        """Download selected Drive files."""

    tools = [StructuredTool.from_function(fn) for fn in (run_script, drive_find, drive_download)]
    stubs = _script_tool_stubs(tools)
    assert "def drive_find(query=..., folder_id=...)" in stubs
    assert not _script_tool_stubs(tools[1:])
    assert len(DEFAULT_GOOGLE_CLOUD_SYSTEM_PROMPT + SPECIALIST_RESULT_RULES) // 4 < 400

    def execute(name, args):
        calls.append((name, args))
        if name == "drive_find":
            items = files if args.get("folder_id") == "folder-1" else ["folder-1"]
            return {"status_code": 200, "message": "Found", "data": items}
        assert name == "drive_download"
        assert args["file_ids"] == files
        return {"status_code": 200, "message": "Downloaded", "data": {"ok": files, "failed": []}}

    source = (
        "folder = tool('drive_find', query='Agent_Profile')\n"
        "if folder['status_code'] == 200:\n"
        "    listing = tool('drive_find', folder_id=folder['data'][0])\n"
        "    if listing['status_code'] == 200:\n"
        "        result = tool('drive_download', file_ids=listing['data'], destination_dir='fixture')\n"
        "        print(json.dumps(result))"
    )
    model = ScriptedLLM([
        {"delegate": "google_cloud"}, {"run_script": source}, {"summary": "19 files downloaded"},
    ])
    goal = "Find Agent_Profile and download everything in it"
    handoff = model.invoke({"goal": goal})
    script = model.invoke({
        "goal": goal, "handoff": handoff,
        "system": DEFAULT_GOOGLE_CLOUD_SYSTEM_PROMPT + SPECIALIST_RESULT_RULES + stubs,
        "descriptions": [tool.description for tool in tools],
    })
    with _bind_script_tool_executor(execute):
        output = run_script(script["run_script"])
    assert json.loads(output["data"]["output"])["data"]["ok"] == files
    model.invoke({"goal": goal, "tool_result": output})
    assert [name for name, _ in calls] == ["drive_find", "drive_find", "drive_download"]
    assert model.calls == 3
    print({"phase6_fake_llm_calls": model.calls, "phase6_tokens_estimated": model.estimated_tokens})
