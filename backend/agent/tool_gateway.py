"""
Tool Gateway for Arya.

Single execution path for every tool call across all agents.
Enforces the Permission Policy, Approval Broker, Undo Points,
Audit Logging, and Output Truncation.
"""

from __future__ import annotations

import json
import inspect
import logging
import os
import time
import contextvars
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import uuid4

from backend.agent.brain_langchain.api_manager.activity_stream import publish_activity
from backend.agent.brain_langchain.api_manager.sqlite_logger import (
    create_tool_execution,
    log_orchestration_event,
    update_tool_execution,
)
from backend.agent.permissions import (
    ApprovalBroker,
    DecidedBy,
    Decision,
    Risk,
    RiskClass,
    classify,
    authorize_tool_call,
    create_undo_snapshot,
    decide,
    log_tool_audit,
    redact_secrets,
)
from backend.agent.script_budget import pause_for_approval, script_tool_expired
from backend.agent.routers import (
    DEFAULT_TOOL_MAXIMUM,
    DEFAULT_TOOL_MINIMUM,
    DEFAULT_TOOL_SCORE_THRESHOLD,
    score_tools,
    select_ranked_tools,
)
from backend.runtime.terminal import truncate_head_tail

logger = logging.getLogger(__name__)

DEFAULT_TOOL_OUTPUT_CAP = 12000
FIXED_TOOLS = ("create_tool", "find_tools", "run_script", "ask_agent")
TOOL_PROMPT_WARN_TOKENS = 4000
SCRIPT_BLOCKED_TOOL_NAMES = frozenset({"run_script", "create_tool", "find_tools", "ask_agent"})
_script_tool_executor: contextvars.ContextVar[Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]]] = contextvars.ContextVar(
    "arya_script_tool_executor", default=None
)


@contextmanager
def _bind_script_tool_executor(executor: Callable[[str, Dict[str, Any]], Dict[str, Any]]):
    token = _script_tool_executor.set(executor)
    try:
        yield
    finally:
        _script_tool_executor.reset(token)


def _get_script_tool_executor():
    return _script_tool_executor.get()


@dataclass
class RunContext:
    run_id: str = field(default_factory=lambda: uuid4().hex)
    step_id: Optional[str] = None
    agent_id: str = "assistant"
    conversation_id: Optional[int] = None
    interactive_id: Optional[int] = None
    task_id: Optional[int] = None
    cwd: Optional[str] = None
    is_remote: bool = False
    approval_callback: Optional[Callable[[Any, Dict[str, Any]], bool]] = None
    create_tool_execution_fn: Optional[Callable] = None
    update_tool_execution_fn: Optional[Callable] = None
    publish_activity_fn: Optional[Callable] = None
    log_orchestration_event_fn: Optional[Callable] = None
    call_stack: List[str] = field(default_factory=list)
    max_peer_depth: int = 2


@dataclass
class ToolResult:
    success: bool
    output: Any
    status: str  # 'completed' | 'denied' | 'failed' | 'blocked'
    error: Optional[str] = None
    duration_ms: float = 0.0
    undo_id: Optional[str] = None
    risk: Optional[Risk] = None
    envelope: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "output": self.output,
            "status": self.status,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "undo_id": self.undo_id,
            "envelope": self.envelope,
        }


def _publish_event(
    ctx: RunContext,
    stage: str,
    status: str,
    **details: Any,
) -> None:
    if ctx.conversation_id is None:
        return
    event = {
        "type": "orchestration_event",
        "event_id": uuid4().hex,
        "run_id": ctx.run_id,
        "step_id": ctx.step_id,
        "interaction_id": ctx.interactive_id,
        "timestamp": time.time(),
        "stage": stage,
        "status": status,
        **details,
    }
    log_event_fn = ctx.log_orchestration_event_fn or log_orchestration_event
    publish_fn = ctx.publish_activity_fn or publish_activity

    if ctx.interactive_id is not None:
        try:
            log_event_fn(ctx.conversation_id, ctx.interactive_id, event)
        except Exception:
            logger.exception("Failed logging orchestration event %s (%s)", stage, status)

    try:
        publish_fn(ctx.conversation_id, event)
    except Exception:
        logger.exception("Failed publishing activity event %s (%s)", stage, status)


def execute_tool(
    tool: Any,
    args: Dict[str, Any],
    ctx: RunContext,
    tool_call_id: Optional[str] = None,
) -> ToolResult:
    """
    Execute any tool through the centralized gateway:
    1. Classify risk
    2. Check permission policy decision (ALLOW / ASK / DENY)
    3. If ASK, prompt via ApprovalBroker or callback
    4. If ALLOW, create undo snapshot if needed, run tool, audit, log events, truncate output
    5. If DENY, log denial and return structured error
    """
    started_at = time.perf_counter()
    tool_name = getattr(tool, "name", str(tool))
    args_dict = dict(args) if isinstance(args, dict) else {"_raw": args}
    from backend.tools.envelope import make_envelope
    from backend.tools.online_policy import WORKSPACE_TOOLS

    if tool_name not in WORKSPACE_TOOLS:
        message = "This tool is unavailable on the hosted instance."
        envelope = make_envelope(403, message)
        return ToolResult(success=False, output=json.dumps(envelope), status="denied", error=message, envelope=envelope)

    call_id = tool_call_id or f"call_{uuid4().hex[:8]}"

    # Context dict for path and command resolution
    ctx_dict = {
        "run_id": ctx.run_id,
        "step_id": ctx.step_id,
        "agent_id": ctx.agent_id,
        "cwd": ctx.cwd,
        "is_remote": ctx.is_remote,
    }

    # 1. Classify
    risk = classify(tool_name, args_dict, ctx=ctx_dict)

    # 2. Decide
    decision, decided_by = decide(tool_name, args_dict, risk, ctx=ctx_dict)

    # 3. Handle ASK
    if decision == Decision.ASK:
        # Check if legacy approval_callback permits it
        if ctx.approval_callback is not None:
            approved = False
            try:
                with pause_for_approval():
                    approved = ctx.approval_callback(tool, args_dict)
            except Exception:
                approved = False

            if approved:
                decision = Decision.ALLOW
                decided_by = DecidedBy.USER
            else:
                decision = Decision.DENY
                decided_by = DecidedBy.USER
        elif os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("TEST_ALLOW_APPROVAL_WAIT"):
            decision = Decision.DENY
            decided_by = DecidedBy.POLICY
        else:
            # Route through thread-safe ApprovalBroker
            broker = ApprovalBroker.get_instance()
            req = broker.create_request(
                run_id=ctx.run_id,
                step_id=ctx.step_id or "step-1",
                agent_id=ctx.agent_id,
                tool=tool_name,
                exact_command_or_args=args_dict,
                cwd=ctx.cwd or "",
                risk=risk,
            )
            _publish_event(
                ctx,
                stage="approval_request",
                status="pending",
                approval_id=req.id,
                agent_id=ctx.agent_id,
                tool_name=tool_name,
                tool_call_id=call_id,
                risk=risk.to_dict(),
                command_or_args=redact_secrets(args_dict),
            )

            # Wait for user resolution or timeout
            with pause_for_approval():
                decision_raw, decided_by = broker.await_decision(req)
            decision = Decision.ALLOW if decision_raw == Decision.ALLOW else Decision.DENY

            _publish_event(
                ctx,
                stage="approval_resolved",
                status="completed" if decision == Decision.ALLOW else "denied",
                approval_id=req.id,
                agent_id=ctx.agent_id,
                tool_name=tool_name,
                decision=decision,
                decided_by=decided_by,
            )

    # 4. Handle DENY
    duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
    if decision == Decision.DENY:
        denial_reason = (
            f"Execution denied by {decided_by}."
            if not risk.reasons
            else f"Execution denied by {decided_by}. Reason: {'; '.join(risk.reasons)}"
        )
        status_code = "denied_by_user" if decided_by == DecidedBy.USER else "denied_by_policy"

        _publish_event(
            ctx,
            stage="tool",
            status="blocked",
            agent_id=ctx.agent_id,
            tool_name=tool_name,
            tool_call_id=call_id,
            error=status_code,
            reason=denial_reason,
            duration_ms=duration_ms,
        )

        log_tool_audit(
            run_id=ctx.run_id,
            step_id=ctx.step_id,
            agent_id=ctx.agent_id,
            tool=tool_name,
            args=args_dict,
            risk=risk,
            decision=Decision.DENY,
            decided_by=decided_by,
            result_status="denied",
            duration_ms=duration_ms,
        )

        structured_denial = {
            "status": status_code,
            "error": denial_reason,
            "reasons": risk.reasons,
            "tool": tool_name,
        }
        return ToolResult(
            success=False,
            output=json.dumps(structured_denial, ensure_ascii=False),
            status="denied",
            error=denial_reason,
            duration_ms=duration_ms,
            risk=risk,
        )

    # 5. Handle ALLOW
    # Check for Undo Point snapshot on destructive file operations
    undo_id: Optional[str] = None
    if RiskClass.DELETE in risk.classes or (RiskClass.WRITE in risk.classes and risk.paths):
        undo_id, undo_warn = create_undo_snapshot(ctx.run_id, risk.paths)
        if undo_warn:
            logger.warning("Undo warning for %s: %s", tool_name, undo_warn)

    # Log tool start in database & events
    tool_exec_id: Optional[int] = None
    create_exec_fn = ctx.create_tool_execution_fn or create_tool_execution
    update_exec_fn = ctx.update_tool_execution_fn or update_tool_execution

    if ctx.conversation_id is not None and ctx.interactive_id is not None:
        try:
            tool_exec_id = create_exec_fn(
                conversation_id=ctx.conversation_id,
                interaction_id=ctx.interactive_id,
                task_id=ctx.task_id,
                name=tool_name,
                parameters=redact_secrets(args_dict),
                tool_call_id=str(call_id),
            )
        except Exception:
            logger.exception("Failed logging tool execution start %s", tool_name)

    _publish_event(
        ctx,
        stage="tool",
        status="started",
        agent_id=ctx.agent_id,
        tool_name=tool_name,
        tool_call_id=call_id,
    )

    # Execute tool
    output_raw: Any = None
    exec_error: Optional[str] = None
    is_success = True
    argument_error: Optional[str] = None

    try:
        schema = getattr(tool, "args_schema", None)
        if schema is not None:
            try:
                schema.model_validate(args_dict)
            except AttributeError:
                schema.parse_obj(args_dict)
            except Exception as exc:
                if exc.__class__.__name__ == "ValidationError":
                    argument_error = str(exc)
                else:
                    raise
        elif callable(tool) and not hasattr(tool, "invoke"):
            try:
                inspect.signature(tool).bind(**args_dict)
            except TypeError as exc:
                argument_error = str(exc)
        if argument_error:
            raise ValueError(argument_error)
        if script_tool_expired():
            from backend.tools.envelope import make_envelope

            output_raw = make_envelope(408, "Script tool call expired before invocation")
        elif hasattr(tool, "invoke"):
            if tool_name == "run_script":
                def execute_script_tool(name: str, script_args: Dict[str, Any]) -> Dict[str, Any]:
                    from backend.agent.agent_profiles import get_agent_profile
                    from backend.tools.features import get_langchain_tools

                    profile = get_agent_profile(ctx.agent_id) or {}
                    allowed_names = set(profile.get("tool_names") or [])
                    if "*" in allowed_names:
                        allowed_names = {item.name for item in get_langchain_tools()}
                    tool_map = {item.name: item for item in get_langchain_tools()}
                    target = tool_map.get(name)
                    blocked_fixed = name in SCRIPT_BLOCKED_TOOL_NAMES
                    if blocked_fixed or target is None or name not in allowed_names:
                        reason = (
                            "This fixed tool is unavailable inside scripts"
                            if blocked_fixed
                            else "Script tool call is unavailable or outside the caller profile"
                        )
                        scope_risk = Risk(
                            classes={RiskClass.UNKNOWN},
                            level="high",
                            reasons=[reason],
                        )
                        try:
                            log_tool_audit(
                                run_id=ctx.run_id,
                                step_id=ctx.step_id,
                                agent_id=ctx.agent_id,
                                tool=name,
                                args=script_args,
                                risk=scope_risk,
                                decision=Decision.DENY,
                                decided_by=DecidedBy.POLICY,
                                result_status="denied",
                                duration_ms=0.0,
                            )
                        except Exception:
                            logger.exception("Could not audit blocked script tool call %s", name)
                        return {"status_code": 403, "message": reason, "data": None}
                    nested_context = RunContext(
                        run_id=ctx.run_id,
                        step_id=ctx.step_id,
                        agent_id=ctx.agent_id,
                        conversation_id=ctx.conversation_id,
                        interactive_id=ctx.interactive_id,
                        task_id=ctx.task_id,
                        cwd=ctx.cwd,
                        is_remote=ctx.is_remote,
                        approval_callback=ctx.approval_callback,
                        create_tool_execution_fn=ctx.create_tool_execution_fn,
                        update_tool_execution_fn=ctx.update_tool_execution_fn,
                        publish_activity_fn=ctx.publish_activity_fn,
                        log_orchestration_event_fn=ctx.log_orchestration_event_fn,
                    )
                    nested = execute_tool(target, script_args, nested_context, tool_call_id=f"script-{uuid4().hex[:12]}")
                    if nested.status == "denied":
                        return {"status_code": 403, "message": nested.error or "Tool call denied", "data": None}
                    if nested.envelope is not None:
                        return nested.envelope
                    return {"status_code": 200, "message": "ok", "data": nested.output}

                with _bind_script_tool_executor(execute_script_tool), authorize_tool_call(tool_name):
                    output_raw = tool.invoke(args_dict)
            else:
                with authorize_tool_call(tool_name):
                    output_raw = tool.invoke(args_dict)
        elif callable(tool):
            with authorize_tool_call(tool_name):
                output_raw = tool(**args_dict)
        else:
            raise TypeError(f"Tool {tool_name} is neither invokable nor callable.")
    except Exception as exc:
        is_success = False
        exec_error = str(exc)
        output_raw = f"Error executing {tool_name}: {exc}"

    duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
    duration_s = duration_ms / 1000.0

    # Validate / normalize universal envelope
    from backend.tools.envelope import make_envelope, wrap_tool_result

    if is_success:
        envelope = wrap_tool_result(output_raw)
        is_success = envelope["status_code"] in (200, 207)
        if not is_success:
            exec_error = envelope["message"]
    else:
        envelope = make_envelope(400 if argument_error else 500, exec_error or "Tool execution failed")

    # Apply secret redaction to envelope
    envelope["message"] = redact_secrets(str(envelope.get("message", "")))
    if envelope.get("data") is not None:
        if isinstance(envelope["data"], str):
            envelope["data"] = redact_secrets(envelope["data"])
        else:
            try:
                redacted_json = redact_secrets(json.dumps(envelope["data"], ensure_ascii=False))
                envelope["data"] = json.loads(redacted_json)
            except Exception:
                envelope["data"] = redact_secrets(str(envelope["data"]))

    # JSON-safe truncation: shorten data field if serialized envelope exceeds cap
    output_str = json.dumps(envelope, ensure_ascii=False)
    if len(output_str) > DEFAULT_TOOL_OUTPUT_CAP and envelope.get("data") is not None:
        overhead = len(json.dumps({**envelope, "data": ""}, ensure_ascii=False))
        budget = max(200, DEFAULT_TOOL_OUTPUT_CAP - overhead)
        data_str = envelope["data"] if isinstance(envelope["data"], str) else json.dumps(envelope["data"], ensure_ascii=False)
        envelope["data"] = truncate_head_tail(data_str, max_chars=budget)
        output_str = json.dumps(envelope, ensure_ascii=False)
    output_truncated = output_str

    # Update tool execution log
    if tool_exec_id is not None:
        try:
            update_exec_fn(
                tool_exec_id,
                "Success" if is_success else "Failed",
                response=output_truncated if is_success else None,
                error=exec_error,
                duration_seconds=duration_s,
            )
        except Exception:
            logger.exception("Failed updating tool execution log %s", tool_name)

    # Publish completion / failure event
    _publish_event(
        ctx,
        stage="tool",
        status="completed" if is_success else "failed",
        agent_id=ctx.agent_id,
        tool_name=tool_name,
        tool_call_id=call_id,
        error=exec_error,
        duration_ms=duration_ms,
        status_code=envelope["status_code"],
        result_preview=output_truncated[:500],
    )

    # Log audit entry
    log_tool_audit(
        run_id=ctx.run_id,
        step_id=ctx.step_id,
        agent_id=ctx.agent_id,
        tool=tool_name,
        args=args_dict,
        risk=risk,
        decision=Decision.ALLOW,
        decided_by=decided_by,
        result_status="success" if is_success else "failed",
        duration_ms=duration_ms,
        undo_id=undo_id,
    )

    result_status = "partial" if envelope["status_code"] == 207 else ("completed" if is_success else "failed")
    return ToolResult(
        success=is_success,
        output=output_truncated,
        status=result_status,
        error=exec_error,
        duration_ms=duration_ms,
        undo_id=undo_id,
        risk=risk,
        envelope=envelope,
    )


# ---------------------------------------------------------------------------
# Specialist Tool Filtering with Pinned Tools
# ---------------------------------------------------------------------------

def filter_specialist_tools(
    agent_id: str,
    request: str,
    allowed_names: List[str],
    pinned_names: List[str],
    tools_map: Dict[str, Any],
    top_k: Optional[int] = None,
    score_threshold: float = DEFAULT_TOOL_SCORE_THRESHOLD,
    minimum_tools: int = DEFAULT_TOOL_MINIMUM,
) -> Tuple[List[Any], List[Dict[str, Any]]]:
    """
    Select threshold-matched tools within a profile allowlist and hard count cap.
    Pinned tools always take precedence; threshold misses fill only the configured minimum.
    """
    allowed_names = list(tools_map) if allowed_names == ["*"] else list(allowed_names)
    allowed_set = set(allowed_names)
    fixed_objs = [tools_map[name] for name in FIXED_TOOLS if name in tools_map]
    fixed_set = {tool.name for tool in fixed_objs}
    pinned_objs = [
        tools_map[name]
        for name in pinned_names
        if name in tools_map and name not in fixed_set
    ]
    pinned_set = {tool.name for tool in pinned_objs} | fixed_set
    pinned_objs = fixed_objs + pinned_objs
    extra_names = [
        name
        for name in allowed_names
        if name in tools_map and name in allowed_set and name not in pinned_set
    ]
    maximum = DEFAULT_TOOL_MAXIMUM if top_k is None else min(top_k, DEFAULT_TOOL_MAXIMUM)
    if maximum < 1:
        raise ValueError("maximum must be at least 1")
    if minimum_tools < 0:
        raise ValueError("minimum_tools must not be negative")
    if len(pinned_objs) > maximum:
        raise ValueError("pinned tools exceed maximum tool count")
    extra_maximum = max(0, maximum - len(pinned_objs))
    extra_minimum = max(0, minimum_tools - len(pinned_objs))

    # Description map
    try:
        from backend.tools.features import load_registry
        registry = load_registry(force=False).get("tools", {})
        descriptions = {
            name: (info.get("description") or name)
            for name, info in registry.items()
            if isinstance(info, dict)
        }
    except Exception:
        descriptions = {}

    ranked = score_tools(request, extra_names, descriptions)
    selected_names = select_ranked_tools(
        ranked,
        score_threshold=score_threshold,
        minimum=extra_minimum,
        maximum=extra_maximum,
        request=request,
        tool_descriptions=descriptions,
    ) if extra_maximum else []
    extra_objs = [tools_map[name] for name in selected_names]

    combined = pinned_objs + extra_objs
    ranked_records = [
        {"name": name, "similarity": score, "pinned": name in pinned_set}
        for name, score in ranked
    ]
    return combined, ranked_records
