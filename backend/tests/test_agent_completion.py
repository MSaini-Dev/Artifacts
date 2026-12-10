from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from backend.agent.single_agent import (
    INCOMPLETE_TASK_PREFIX,
    _call_agent_impl,
)
from backend.agent.context_manager import ContextManager


class FakeTool:
    name = "write_file"

    def __init__(self):
        self.calls = []

    def invoke(self, args):
        self.calls.append(args)
        return {"success": True, "message": "file written"}


class FakeModel:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def bind_tools(self, _tools):
        return self

    def invoke(self, messages):
        self.calls.append(list(messages))
        return next(self.responses)


def test_context_manager_compacts_by_budget_and_retains_archived_source():
    model = FakeModel([
        AIMessage(content="The email was sent; the spreadsheet request remains unresolved.")
    ])
    messages = [
        SystemMessage(content="Agent instructions. Memory: user prefers concise reports."),
        HumanMessage(content="Original user request."),
    ]
    messages.extend(
        item
        for index in range(7)
        for item in (
            HumanMessage(content=f"Historical fact {index}. " + ("detail " * 120)),
            AIMessage(content=f"Verified outcome {index}. " + ("result " * 80)),
        )
    )

    manager = ContextManager(model, context_window_tokens=2200, output_reserve_tokens=100)
    compacted = manager.prepare(messages)

    content = "\n".join(str(getattr(message, "content", "")) for message in compacted)
    summarizer_prompt = model.calls[0][-1].content
    assert "Agent instructions." in content
    assert "Memory: user prefers concise reports." in content
    assert "Original user request." in content
    assert "Earlier context summary" in content
    assert "Verified outcome 6." in content
    assert "Historical fact 0." in summarizer_prompt
    assert manager.archived_context


def test_context_manager_preserves_original_messages_when_summary_fails():
    model = FakeModel([])
    messages = [
        SystemMessage(content="Instructions"),
        HumanMessage(content="Original request."),
        *[
            item
            for index in range(6)
            for item in (
                HumanMessage(content=f"Earlier turn {index}: " + ("detail " * 100)),
                AIMessage(content=f"Result {index}: " + ("outcome " * 100)),
            )
        ],
    ]

    compacted = ContextManager(
        model, context_window_tokens=1200, output_reserve_tokens=100
    ).prepare(messages)

    assert compacted == messages
    assert "Earlier turn 0:" in compacted[2].content


def test_context_manager_keeps_recent_tool_call_and_result_together():
    model = FakeModel([AIMessage(content="Older lookup is complete.")])
    messages = [
        SystemMessage(content="Instructions"),
        HumanMessage(content="Complete the task."),
        HumanMessage(content="Earlier request " + ("detail " * 100)),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "lookup",
                "args": {"query": "older"},
                "id": "old-call",
                "type": "tool_call",
            }],
        ),
        ToolMessage(content="older result " + ("data " * 100), tool_call_id="old-call", name="lookup"),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "lookup",
                "args": {"query": "latest"},
                "id": "latest-call",
                "type": "tool_call",
            }],
        ),
        ToolMessage(content="latest result", tool_call_id="latest-call", name="lookup"),
    ]

    compacted = ContextManager(
        model, context_window_tokens=1500, output_reserve_tokens=100
    ).prepare(messages)
    call_ids = {
        call["id"]
        for message in compacted
        for call in getattr(message, "tool_calls", [])
    }
    result_ids = {
        message.tool_call_id
        for message in compacted
        if isinstance(message, ToolMessage)
    }

    assert "latest-call" in call_ids
    assert "latest-call" in result_ids


def test_context_manager_uses_last_provider_usage_as_estimate_baseline():
    model = FakeModel([AIMessage(content="Short summary.")])
    manager = ContextManager(model, context_window_tokens=1000, output_reserve_tokens=100)
    messages = [
        SystemMessage(content="Instructions"),
        HumanMessage(content="Original request."),
    ]

    manager.prepare(messages)
    manager.record_usage(AIMessage(
        content="",
        additional_kwargs={"usage": {"prompt_tokens": 700, "completion_tokens": 20, "total_tokens": 720}},
    ))

    assert manager.last_usage["prompt_tokens"] == 700
    assert manager._projected_tokens(messages, None) >= 800


def test_context_manager_caps_large_tool_output_and_keeps_full_result_in_run_archive():
    model = FakeModel([])
    large_result = "important provider result " + ("payload " * 2000)
    messages = [
        SystemMessage(content="Instructions"),
        HumanMessage(content="Read the result."),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "read_result",
                "args": {},
                "id": "result-call",
                "type": "tool_call",
            }],
        ),
        ToolMessage(content=large_result, tool_call_id="result-call", name="read_result"),
    ]
    manager = ContextManager(model, context_window_tokens=2000, output_reserve_tokens=100)

    compacted = manager.prepare(messages)

    compacted_result = next(message for message in compacted if isinstance(message, ToolMessage))
    assert len(compacted_result.content) < len(large_result)
    assert "full result retained in run archive" in compacted_result.content
    assert messages[-1].content == large_result
    assert large_result in [message.content for message in manager.archived_context.values()]


def test_action_request_continues_after_plan_and_checks_work():
    tool = FakeTool()
    model = FakeModel([
        AIMessage(content="I will inspect the project and then create the file."),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "write_file",
                "args": {"file_path": "output.py", "content": "value = 1"},
                "id": "write-1",
                "type": "tool_call",
            }],
        ),
        AIMessage(content="The implementation is complete."),
        AIMessage(content="I verified the implementation and it is complete."),
    ])

    result = _call_agent_impl(
        user_prompt="Create the requested Python file.",
        tools=[tool],
        max_turns=4,
        verbose=False,
        model=model,
    )

    assert result == "I verified the implementation and it is complete."
    assert tool.calls == [{"file_path": "output.py", "content": "value = 1"}]
    assert len(model.calls) == 4
    assert isinstance(model.calls[1][-1], HumanMessage)
    assert "Do not finish with a plan" in model.calls[1][-1].content
    assert "verify every requirement" in model.calls[3][-1].content


def test_action_request_without_action_is_reported_incomplete_at_turn_limit():
    model = FakeModel([
        AIMessage(content="Here is the plan. I will create the file next."),
        AIMessage(content="The task was not completed."),
    ])

    result = _call_agent_impl(
        user_prompt="Create a Python file.",
        tools=[],
        max_turns=1,
        verbose=False,
        model=model,
    )

    assert result.startswith(INCOMPLETE_TASK_PREFIX)
    assert len(model.calls) == 2


def test_question_request_can_return_without_forced_tool_execution():
    model = FakeModel([AIMessage(content="Use OAuth consent and the Gmail send scope.")])

    result = _call_agent_impl(
        user_prompt="How do I configure Gmail OAuth?",
        tools=[],
        max_turns=1,
        verbose=False,
        model=model,
    )

    assert result == "Use OAuth consent and the Gmail send scope."
    assert len(model.calls) == 1


def test_action_request_reports_a_concrete_blocker_without_claiming_success():
    model = FakeModel([
        AIMessage(content="I cannot continue without OAuth consent from the account owner.")
    ])

    result = _call_agent_impl(
        user_prompt="Set up Gmail sending.",
        tools=[],
        max_turns=3,
        verbose=False,
        model=model,
    )

    assert result.startswith(INCOMPLETE_TASK_PREFIX)
    assert "OAuth consent" in result
    assert len(model.calls) == 1


def test_direct_agent_blocks_command_tools_without_explicit_approval():
    command_tool = FakeTool()
    command_tool.name = "execute_command"
    model = FakeModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": "execute_command",
                "args": {"command": "Remove-Item important.txt"},
                "id": "command-1",
                "type": "tool_call",
            }],
        ),
        AIMessage(content="The command was blocked."),
    ])

    result = _call_agent_impl(
        user_prompt="How do I inspect the process list?",
        tools=[command_tool],
        max_turns=2,
        verbose=False,
        model=model,
    )

    assert result == "The command was blocked."
    assert command_tool.calls == []
    assert "Approval denied or unavailable" in model.calls[1][-1].content


def test_progress_report_after_verification_prompt_keeps_working(monkeypatch):
    monkeypatch.setattr(
        ContextManager,
        "prepare",
        lambda _self, messages, _tools=None: list(messages),
    )
    tool = FakeTool()
    model = FakeModel([
        AIMessage(content="I will create the file."),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "write_file",
                "args": {"file_path": "output.py", "content": "value = 1"},
                "id": "write-2",
                "type": "tool_call",
            }],
        ),
        AIMessage(content="The file is created; next I will run tests."),
        AIMessage(content="I have not yet run tests; next steps are to run them."),
        AIMessage(content="Tests passed and all requested work is complete."),
    ])

    result = _call_agent_impl(
        user_prompt="Create and test the requested Python file.",
        tools=[tool],
        max_turns=5,
        verbose=False,
        model=model,
    )

    assert result == "Tests passed and all requested work is complete."
    assert len(model.calls) == 5
    assert "verify every requirement" in model.calls[3][-1].content
    assert "continue" in model.calls[4][-1].content.lower()


def test_blocker_after_partial_action_is_not_reported_as_success():
    tool = FakeTool()
    model = FakeModel([
        AIMessage(content="I will create the email tool."),
        AIMessage(
            content="",
            tool_calls=[{
                "name": "write_file",
                "args": {"file_path": "send_email.py", "content": "pass"},
                "id": "write-3",
                "type": "tool_call",
            }],
        ),
        AIMessage(content="I cannot send email until OAuth consent is granted."),
    ])

    result = _call_agent_impl(
        user_prompt="Create a Gmail tool and send an email.",
        tools=[tool],
        max_turns=3,
        verbose=False,
        model=model,
    )

    assert result.startswith(INCOMPLETE_TASK_PREFIX)
    assert "OAuth consent" in result
