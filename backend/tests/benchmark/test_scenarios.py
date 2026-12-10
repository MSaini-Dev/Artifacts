import json
import math
import re
import sqlite3
import threading
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

import backend.agent.agent_profiles as agent_profiles
import backend.agent.embeddings as embeddings
import backend.agent.orchestrator as orchestrator
import backend.agent.routers as routers
import backend.memory.index as memory_index
from backend.agent.blackboard import Blackboard
from backend.agent.context_manager import ContextManager, _estimate_tokens
from backend.agent.scheduler import Scheduler
from backend.agent.taskgraph import StepStatus, TaskGraph, TaskStep
from backend.memory.extractor import ExtractionResult
from backend.memory.models import Fact
from backend.memory.provider import MemoryProvider


TRIALS = range(1, 4)


def _emit(scenario, trial, **metrics):
    print(
        "BENCHMARK_RESULT "
        + json.dumps(
            {"scenario": scenario, "trial": trial, **metrics},
            ensure_ascii=True,
            sort_keys=True,
        )
    )


class _SummaryModel:
    max_tokens = 100

    def invoke(self, messages):
        source = str(messages[-1].content)
        facts = re.findall(r"KEEP_FACT: ([^\n]+)", source)
        return AIMessage(content="\n".join(facts))


@pytest.mark.parametrize("trial", TRIALS)
def test_long_context_retains_early_facts_and_recent_turns(trial):
    system = SystemMessage(content="You are a project assistant.")
    first_user = HumanMessage(content="Prepare a migration plan for Project Orion.")
    messages = [system, first_user]
    required_facts = [
        "project_id=ORION-17",
        "deadline=2026-12-20",
    ]
    for turn in range(18):
        content = f"Historical progress {turn}. " + ("routine status details " * 24)
        if turn == 1:
            content += "\n".join(f"KEEP_FACT: {fact}" for fact in required_facts)
        messages.extend([
            AIMessage(content=content),
            HumanMessage(
                content=f"Follow-up {turn}: review the migration. "
                + ("additional question context " * 12)
            ),
        ])
    latest = HumanMessage(content="Finalize using the saved project ID and deadline.")
    messages.append(latest)

    manager = ContextManager(
        _SummaryModel(),
        context_window_tokens=2400,
        output_reserve_tokens=100,
    )
    tokens_before = _estimate_tokens(messages)
    packed = manager.prepare(messages)
    tokens_after = _estimate_tokens(packed)
    packed_text = "\n".join(str(message.content) for message in packed)

    retained_facts = sum(fact in packed_text for fact in required_facts)
    _emit(
        "long_context_retention",
        trial,
        tokens_before=tokens_before,
        tokens_after=tokens_after,
        retained_facts=retained_facts,
        required_facts=len(required_facts),
        wrong_tool_calls=0,
        duplicate_tool_calls=0,
    )
    assert packed[0] == system
    assert first_user in packed
    assert latest in packed
    assert retained_facts == len(required_facts)
    assert tokens_after < tokens_before
    assert tokens_after + 100 <= 2400 * 0.75


class _FactExtractor:
    def __init__(self, fact):
        self.fact = fact

    def extract(self, _conversation):
        return ExtractionResult([self.fact])

    def is_high_confidence(self, _fact):
        return True


@pytest.mark.parametrize("trial", TRIALS)
def test_cross_session_memory_recalls_saved_fact(tmp_path, monkeypatch, trial):
    monkeypatch.setattr(memory_index, "embed_batch", lambda texts: [[1.0, 0.0] for _ in texts])
    monkeypatch.setattr(memory_index, "embed", lambda _text: [1.0, 0.0])
    fact = Fact(
        category="preference",
        title="Weekly report format",
        content="Weekly status reports should be concise and use CSV tables.",
        source_conversation="benchmark-session-a",
        source_date=None,
        confidence=0.95,
    )
    vault_path = tmp_path / "memory-vault"
    writer = MemoryProvider(vault_path)
    writer.extractor = _FactExtractor(fact)
    saved = writer.sync_turn({
        "conversation_id": f"benchmark-{trial}",
        "user_prompt": "Remember my reporting preference.",
        "assistant_answer": "I will use concise CSV tables for weekly status reports.",
    })

    fresh_session = MemoryProvider(vault_path)
    hits = fresh_session.prefetch("How should weekly status reports be formatted?")
    rendered = "\n".join(hit.format() for hit in hits)
    retained_facts = int(fact.content in rendered)
    token_cost = sum(max(1, math.ceil(len(hit.format()) / 4)) for hit in hits)

    _emit(
        "cross_session_memory",
        trial,
        saved_facts=saved["saved"],
        retrieved_hits=len(hits),
        retained_facts=retained_facts,
        estimated_recall_tokens=token_cost,
        wrong_tool_calls=0,
        duplicate_tool_calls=0,
    )
    assert saved["saved"] == 1
    assert retained_facts == 1
    assert token_cost <= 480


@pytest.mark.parametrize("trial", TRIALS)
def test_dependency_planning_orders_steps_and_shares_outputs(trial):
    independent = {"collect", "analyze"}
    barrier = threading.Barrier(2)
    dispatch_order = []
    dependency_inputs = {}
    lock = threading.Lock()
    graph = TaskGraph([
        TaskStep(id="collect", title="Collect data", agent="research", instruction="Collect data"),
        TaskStep(id="analyze", title="Analyze data", agent="analyst", instruction="Analyze data"),
        TaskStep(
            id="publish",
            title="Publish report",
            agent="writer",
            instruction="Publish the report",
            dependencies=["collect", "analyze"],
            acceptance_criteria=["Both inputs are included."],
        ),
    ])
    blackboard = Blackboard(run_id=f"benchmark-plan-{trial}", goal="Prepare report")

    def execute(step, board, _run_ctx):
        with lock:
            dispatch_order.append(step.id)
        if step.id in independent:
            barrier.wait(timeout=3)
            return {"status": "done", "summary": f"{step.id}-result"}
        dependency_inputs.update({
            dependency: board.get_step_output(dependency)
            for dependency in step.dependencies
        })
        return {"status": "done", "summary": "Report includes both inputs."}

    Scheduler(
        graph,
        blackboard,
        execute,
        concurrency_limit=2,
    ).run()
    prompt_tokens = _estimate_tokens([
        HumanMessage(content="Publish report using collect-result and analyze-result.")
    ])
    retained_facts = sum(
        dependency_inputs.get(step) == f"{step}-result"
        for step in independent
    )
    dependency_started_after_inputs = (
        dispatch_order.index("publish") >= 2
        and set(dispatch_order[:2]) == independent
    )

    _emit(
        "planning_with_dependencies",
        trial,
        completed_steps=sum(step.status == StepStatus.COMPLETED for step in graph.steps.values()),
        retained_dependency_outputs=retained_facts,
        independent_steps_dispatched_first=dependency_started_after_inputs,
        estimated_prompt_tokens=prompt_tokens,
        wrong_tool_calls=0,
        duplicate_tool_calls=0,
    )
    assert graph.is_finished()
    assert not graph.has_failures()
    assert retained_facts == 2
    assert dependency_started_after_inputs
    assert blackboard.get_step_output("publish") == "Report includes both inputs."


@pytest.mark.parametrize("trial", TRIALS)
def test_tool_selection_records_relevant_and_wrong_candidates(monkeypatch, trial):
    hash_embedder = embeddings.HashEmbedder()
    monkeypatch.setattr(routers, "embed_batch", hash_embedder.embed_batch)
    request = "Download the quarterly report from my Google Drive folder"
    names = [
        "search_drive_files",
        "download_export_drive_file",
        "manage_tasklists",
        "send_email",
        "delete_drive_file",
        "browser_search",
        "list_tasks",
    ]
    descriptions = {
        "search_drive_files": "Search Google Drive files by name or query",
        "download_export_drive_file": "Download or export a Google Drive file",
        "manage_tasklists": "List and manage Google Tasks task lists",
        "send_email": "Send an email using Gmail",
        "delete_drive_file": "Delete a file from Google Drive",
        "browser_search": "Search the web in a browser",
        "list_tasks": "List Google Tasks",
    }
    expected = {"search_drive_files", "download_export_drive_file"}
    selected = routers.route_tools(
        request,
        names,
        descriptions,
    )
    correct = expected.intersection(selected)
    wrong = set(selected) - expected
    missing = expected - set(selected)
    schema_tokens = _estimate_tokens(
        [HumanMessage(content=request)],
        [{"name": name, "description": descriptions[name]} for name in selected],
    )

    _emit(
        "tool_selection",
        trial,
        embedding_backend="hash",
        selected_tools=selected,
        expected_tools=sorted(expected),
        correct_tools=len(correct),
        wrong_tool_candidates=sorted(wrong),
        missing_tools=sorted(missing),
        precision=round(len(correct) / len(selected), 3) if selected else 1.0,
        recall=round(len(correct) / len(expected), 3),
        strict_selection_pass=not wrong,
        exact_argument_accuracy="not_measured_without_model_call",
        estimated_request_tokens=schema_tokens,
        duplicate_tool_calls=0,
    )
    assert expected.issubset(selected)
    assert len(selected) <= 15
    assert len(correct) == 2
    assert not wrong
    assert not missing


@pytest.mark.parametrize("trial", TRIALS)
def test_real_embedding_tool_selection(monkeypatch, trial):
    embeddings._default_embedder = None
    monkeypatch.setenv("ARYA_EMBEDDING_BACKEND", "sentence_transformers")
    monkeypatch.setattr(routers, "embed_batch", embeddings.embed_batch)
    request = "Download the quarterly report from my Google Drive folder"
    names = [
        "search_drive_files",
        "download_export_drive_file",
        "manage_tasklists",
        "send_email",
        "delete_drive_file",
        "browser_search",
        "list_tasks",
    ]
    descriptions = {
        "search_drive_files": "Search Google Drive files by name or query",
        "download_export_drive_file": "Download or export a Google Drive file",
        "manage_tasklists": "List and manage Google Tasks task lists",
        "send_email": "Send an email using Gmail",
        "delete_drive_file": "Delete a file from Google Drive",
        "browser_search": "Search the web in a browser",
        "list_tasks": "List Google Tasks",
    }
    expected = {"search_drive_files", "download_export_drive_file"}
    selected = routers.route_tools(
        request,
        names,
        descriptions,
    )
    correct = expected.intersection(selected)
    wrong = set(selected) - expected
    missing = expected - set(selected)
    _emit(
        "tool_selection_real_embedding",
        trial,
        embedding_backend="sentence_transformers/all-MiniLM-L6-v2",
        selected_tools=selected,
        expected_tools=sorted(expected),
        correct_tools=len(correct),
        wrong_tool_candidates=sorted(wrong),
        missing_tools=sorted(missing),
        precision=round(len(correct) / len(selected), 3) if selected else 1.0,
        recall=round(len(correct) / len(expected), 3),
        strict_selection_pass=not wrong,
        duplicate_tool_calls=0,
    )
    assert expected.issubset(selected)
    assert not wrong
    assert not missing


class _SequenceModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.messages = []

    def bind_tools(self, _tools):
        return self

    def invoke(self, messages):
        self.messages.append(list(messages))
        return self.responses.pop(0)


def _tool_call(name, call_id="benchmark-call", args=None):
    return AIMessage(
        content="",
        tool_calls=[{
            "name": name,
            "args": args if args is not None else {"query": "ORION-17"},
            "id": call_id,
            "type": "tool_call",
        }],
    )


def _final(status="done", summary="Task complete"):
    return AIMessage(content=json.dumps({
        "status": status,
        "summary": summary,
        "artifacts": [],
        "error": None,
        "steps_used": 1,
    }))


@pytest.mark.parametrize("trial", TRIALS)
def test_failure_recovery_retries_safely_and_resumes_without_duplicates(
    monkeypatch, trial
):
    tool = SimpleNamespace(name="lookup_record", description="Look up a record")
    execution_results = [
        SimpleNamespace(output="Temporary network timeout.", status="failed", error="Temporary network timeout."),
        SimpleNamespace(output="Record found.", status="success", error=None),
    ]
    executed = []
    checkpoints = []
    monkeypatch.setattr(
        orchestrator,
        "get_agent_profile",
        lambda _agent_id: {"system_prompt": "You are a benchmark specialist."},
    )
    monkeypatch.setattr(
        orchestrator,
        "save_specialist_checkpoint",
        lambda **kwargs: checkpoints.append(kwargs),
    )
    monkeypatch.setattr(
        orchestrator,
        "execute_tool",
        lambda _tool, args, _ctx, tool_call_id=None: (
            executed.append((tool.name, args, tool_call_id)) or execution_results.pop(0)
        ),
    )
    transient_model = _SequenceModel([
        _tool_call("lookup_record", "retry-1"),
        _tool_call("lookup_record", "retry-2"),
        _final(summary="Record found after a transient retry"),
    ])
    monkeypatch.setattr(orchestrator, "BrainChatModel", lambda **_kwargs: transient_model)
    transient = orchestrator._run_specialist(
        agent_id="research",
        request="Look up record ORION-17",
        tools=[tool],
        max_turns=3,
        verbose=False,
        checkpoint_run_id=f"benchmark-retry-{trial}",
        checkpoint_step_id="retry",
    )

    denied_tool = SimpleNamespace(name="write_file", description="Write a file")
    denied_calls = []
    monkeypatch.setattr(
        orchestrator,
        "execute_tool",
        lambda *_args, **_kwargs: (
            denied_calls.append("write_file")
            or SimpleNamespace(output="Approval denied.", status="denied", error="Approval denied.")
        ),
    )
    denied_model = _SequenceModel([
        _tool_call("write_file", "approval-1"),
        _final(summary="Stopped after approval was denied"),
    ])
    monkeypatch.setattr(
        orchestrator, "BrainChatModel", lambda **_kwargs: denied_model
    )
    denied = orchestrator._run_specialist(
        agent_id="machine",
        request="Write a protected file",
        tools=[denied_tool],
        max_turns=2,
        verbose=False,
    )

    resume_tool = SimpleNamespace(name="write_file", description="Write a file")
    resume_calls = []
    monkeypatch.setattr(
        orchestrator,
        "execute_tool",
        lambda *_args, **_kwargs: (
            resume_calls.append("write_file")
            or SimpleNamespace(output="File saved.", status="success", error=None)
        ),
    )
    first_attempt_model = _SequenceModel([_tool_call("write_file", "resume-1")])
    monkeypatch.setattr(orchestrator, "BrainChatModel", lambda **_kwargs: first_attempt_model)
    paused = orchestrator._run_specialist(
        agent_id="machine",
        request="Save the report",
        tools=[resume_tool],
        max_turns=1,
        verbose=False,
        checkpoint_run_id=f"benchmark-resume-{trial}",
        checkpoint_step_id="save",
    )
    saved_checkpoint = checkpoints[-1]
    resume_checkpoint = {
        "agent_id": saved_checkpoint["agent_id"],
        "request": saved_checkpoint["request"],
        "status": "paused",
        "state": saved_checkpoint["state"],
    }
    resumed_model = _SequenceModel([_final(summary="Report saved")])
    monkeypatch.setattr(
        orchestrator, "BrainChatModel", lambda **_kwargs: resumed_model
    )
    resumed = orchestrator._run_specialist(
        agent_id="machine",
        request="Save the report",
        tools=[resume_tool],
        max_turns=1,
        verbose=False,
        checkpoint_run_id=f"benchmark-resume-{trial}",
        checkpoint_step_id="save",
        resume_checkpoint=resume_checkpoint,
    )

    token_costs = {
        "transient_retry": sum(
            _estimate_tokens(messages, [{"name": "lookup_record", "description": tool.description}])
            for messages in transient_model.messages
        ),
        "approval_block": sum(
            _estimate_tokens(messages, [{"name": "write_file", "description": denied_tool.description}])
            for messages in denied_model.messages
        ),
        "turn_limit_pause": sum(
            _estimate_tokens(messages, [{"name": "write_file", "description": resume_tool.description}])
            for messages in first_attempt_model.messages
        ),
        "resume": sum(
            _estimate_tokens(messages, [{"name": "write_file", "description": resume_tool.description}])
            for messages in resumed_model.messages
        ),
    }
    token_cost = sum(token_costs.values())
    wrong_tool_calls = len(denied_calls) if denied["status"] != "blocked" else 0
    duplicate_tool_calls = max(0, len(resume_calls) - 1)
    _emit(
        "failure_recovery",
        trial,
        transient_status=transient["status"],
        transient_attempts=2,
        approval_status=denied["status"],
        approval_tool_calls=len(denied_calls),
        turn_limit_error=paused.get("error"),
        resumed_status=resumed["status"],
        resume_tool_executions=len(resume_calls),
        wrong_tool_calls=wrong_tool_calls,
        duplicate_tool_calls=duplicate_tool_calls,
        estimated_request_tokens=token_cost,
        estimated_request_tokens_by_case=token_costs,
    )
    assert transient["status"] == "done"
    assert len(executed) == 2
    assert denied["status"] == "blocked"
    assert len(denied_calls) == 1
    assert paused["error"] == "max_turns_reached"
    assert resumed["status"] == "done"
    assert resume_calls == ["write_file"]
    assert wrong_tool_calls == 0
    assert duplicate_tool_calls == 0


@pytest.mark.parametrize("trial", TRIALS)
def test_dynamic_agent_uses_saved_profile_and_existing_tool(
    tmp_path, monkeypatch, trial
):
    database = tmp_path / "agent-profiles.sqlite3"

    def connect():
        connection = sqlite3.connect(database)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(agent_profiles, "get_db_connection", connect)
    monkeypatch.setattr(
        agent_profiles,
        "load_registry",
        lambda **_kwargs: {
            "tools": {
                "existing_lookup": {
                    "module": "benchmark.tools",
                    "status": "valid",
                    "enabled": True,
                }
            }
        },
    )
    hash_embedder = embeddings.HashEmbedder()
    monkeypatch.setattr(routers, "embed_batch", hash_embedder.embed_batch)
    profile = agent_profiles.save_agent_profile({
        "name": "Release Notes Specialist",
        "description": "Finds release notes and organizes software update information.",
        "system_prompt": "Use the existing lookup tool and report verified release notes.",
        "tool_names": ["existing_lookup"],
        "pinned_tools": ["existing_lookup"],
    })
    candidates = routers.route_agents(
        "Find release notes for the latest software update",
        [
            profile,
            {
                "id": "unrelated",
                "name": "Unrelated",
                "description": "Handles calendar scheduling and meeting invitations.",
            },
        ],
        threshold=0.15,
        fallback_count=1,
    )
    tool = SimpleNamespace(name="existing_lookup", description="Look up existing release notes")
    tool_calls = []
    monkeypatch.setattr(orchestrator, "get_agent_profile", agent_profiles.get_agent_profile)
    monkeypatch.setattr(
        orchestrator,
        "execute_tool",
        lambda _tool, args, _ctx, tool_call_id=None: (
            tool_calls.append((args, tool_call_id))
            or SimpleNamespace(output="Release 4.2 notes found.", status="success", error=None)
        ),
    )
    expected_args = {"query": "latest software update"}
    model = _SequenceModel([
        _tool_call("existing_lookup", "dynamic-1", args=expected_args),
        _final(summary="Release 4.2 notes found"),
    ])
    monkeypatch.setattr(orchestrator, "BrainChatModel", lambda **_kwargs: model)
    result = orchestrator._run_specialist(
        agent_id=profile["id"],
        request="Find release notes for the latest software update",
        tools=[tool],
        max_turns=2,
        verbose=False,
    )
    token_cost = sum(
        _estimate_tokens(messages, [{"name": tool.name, "description": tool.description}])
        for messages in model.messages
    )
    _emit(
        "dynamic_agent_creation",
        trial,
        profile_created=bool(agent_profiles.get_agent_profile(profile["id"])),
        selected_agent_ids=[candidate["id"] for candidate in candidates],
        routed_to_created_profile=bool(candidates and candidates[0]["id"] == profile["id"]),
        existing_tool_calls=len(tool_calls),
        exact_arguments=tool_calls[0][0] == expected_args if tool_calls else False,
        wrong_tool_calls=int(bool(tool_calls) and tool_calls[0][0] != expected_args),
        result_status=result["status"],
        estimated_request_tokens=token_cost,
        duplicate_tool_calls=max(0, len(tool_calls) - 1),
    )
    assert profile["id"] != "assistant"
    assert "existing_lookup" in profile["tool_names"]
    assert candidates and candidates[0]["id"] == profile["id"]
    assert result["status"] == "done"
    assert len(tool_calls) == 1
    assert tool_calls[0][0] == expected_args
