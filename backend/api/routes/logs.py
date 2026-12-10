"""Logs API endpoints."""

import re
from datetime import datetime
from typing import Optional

from fastapi import APIRouter

from ..shared import (
    Any,
    Dict,
    HTTPException,
    List,
    _clean_user_message,
    _load_api_call_interactions,
    get_db_connection,
    init_logging_schema,
    json,
)


router = APIRouter()


def _api_task_name(api_calls: List[Dict[str, Any]]) -> str:
    payload_text = next((call["Payload"] for call in api_calls if call.get("Payload")), None)
    if not payload_text:
        return "LLM API"
    try:
        payload = json.loads(payload_text)
    except (TypeError, ValueError):
        return "LLM API"

    messages = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(messages, list):
        return "LLM API"
    system_prompt = next(
        (
            message.get("content", "")
            for message in messages
            if isinstance(message, dict) and message.get("role") == "system"
        ),
        "",
    )
    if "## Final answer phase" in system_prompt:
        return "Arya · Final answer"
    if system_prompt.startswith("You are Arya, a task coordinator"):
        return "Arya · Coordinator"
    if system_prompt.startswith("You are Arya, an intelligent task planner"):
        return "Arya · Planner"
    if system_prompt.startswith("You are Arya, analyzing"):
        return "Arya · Recovery"
    if system_prompt.startswith("You are Arya, synthesizing"):
        return "Arya · Synthesis"
    if "You are the Google services specialist." in system_prompt:
        return "Google services specialist"
    specialist = re.search(
        r"(?im)^\s*You are the (.+?) specialist(?: agent)?[.!]?\s*$",
        system_prompt,
    )
    if specialist:
        return specialist.group(1).strip()
    if system_prompt.startswith("You are Arya"):
        return "Arya"
    return "LLM API"


def _orchestration_agent_name(
    events: List[Dict[str, Any]],
    task_started_at: str,
) -> Optional[str]:
    try:
        task_timestamp = datetime.fromisoformat(task_started_at).timestamp()
    except (TypeError, ValueError, OSError):
        return None

    agent_names: Dict[str, str] = {}
    for event in events:
        for agent in event.get("selected_agents", []):
            if isinstance(agent, dict) and agent.get("id") and agent.get("name"):
                agent_names[str(agent["id"])] = str(agent["name"])

    active_specialists: Dict[tuple, float] = {}
    intervals = []
    for event in sorted(events, key=lambda item: item.get("timestamp", 0)):
        if event.get("stage") != "specialist" or not event.get("agent_id"):
            continue
        step_id = str(event.get("step_id") or "")
        agent_id = str(event["agent_id"])
        key = (step_id, agent_id)
        event_timestamp = event.get("timestamp")
        if not isinstance(event_timestamp, (int, float)):
            continue

        if event.get("status") == "started":
            active_specialists[key] = event_timestamp
        elif key in active_specialists:
            started_at = active_specialists.pop(key)
            intervals.append((started_at, event_timestamp, agent_id))

    intervals.extend(
        (started_at, float("inf"), agent_id)
        for (_, agent_id), started_at in active_specialists.items()
    )
    matching_agents = [
        agent_id
        for started_at, completed_at, agent_id in intervals
        if started_at <= task_timestamp <= completed_at
    ]
    if not matching_agents:
        return None

    agent_id = matching_agents[-1]
    return agent_names.get(agent_id) or agent_id.replace("_", " ").title()


def _api_task_status(
    api_calls: List[Dict[str, Any]],
    successful_calls: List[Dict[str, Any]],
    is_running: bool,
) -> str:
    if is_running:
        return "Running"
    if not successful_calls:
        return "Failed"

    response = successful_calls[-1].get("Response")
    try:
        result = json.loads(response) if isinstance(response, str) else response
    except (TypeError, ValueError):
        return "Success"
    if isinstance(result, dict):
        status = str(result.get("status", "")).lower()
        if status == "blocked":
            return "Blocked"
        if status == "failed":
            return "Failed"
        if status == "partial":
            return "Partial"
    return "Success"


@router.get("/api/logs/conversations")
def get_conversations(limit: int = 20):
    init_logging_schema()
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM Conversation ORDER BY ID DESC LIMIT ?",
            (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


@router.get("/api/logs/conversations/{conv_id}")
def get_conversation_details(conv_id: int):
    init_logging_schema()
    with get_db_connection() as conn:
        conv = conn.execute("SELECT * FROM Conversation WHERE ID = ?", (conv_id,)).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")

        result_interactives = []
        for calls in _load_api_call_interactions(conn, conv_id):
            interaction_id = calls[0]["Interaction_Id"]
            orchestration_events = [
                json.loads(row["Payload"])
                for row in conn.execute(
                    """
                    SELECT Payload FROM Orchestration_Event
                    WHERE Conversation_Id = ? AND Interaction_Id = ?
                      AND Event_Type = 'orchestration_event'
                    ORDER BY ID
                    """,
                    (conv_id, interaction_id),
                ).fetchall()
            ]
            run_prompt = next(
                (
                    event["prompt"]
                    for event in orchestration_events
                    if event.get("stage") == "run"
                    and event.get("status") == "started"
                    and event.get("prompt")
                ),
                None,
            )
            iteration_groups: Dict[int, List[Dict[str, Any]]] = {}
            for call in calls:
                iteration_groups.setdefault(call["Iteration_Id"], []).append(call)
            tool_rows = conn.execute(
                """
                SELECT * FROM Tool_Execution
                WHERE Conversation_Id = ? AND Interaction_Id = ?
                ORDER BY Timestamp ASC, ID ASC
                """,
                (conv_id, calls[0]["Interaction_Id"]),
            ).fetchall()
            task_records = []
            execution_records = []
            for task_id, api_calls in iteration_groups.items():
                successful_calls = [
                    call for call in api_calls if call["Request_Status"] == "Success"
                ]
                first_call = api_calls[0]
                task_started_at = next(
                    (
                        call["Task_Started_At"]
                        for call in api_calls
                        if call["Task_Started_At"]
                    ),
                    first_call["Timestamp"],
                )
                task_duration = next(
                    (
                        call["Task_Duration_Seconds"]
                        for call in api_calls
                        if call["Task_Duration_Seconds"] is not None
                    ),
                    None,
                )
                task_is_running = any(
                    not call["Task_Is_Complete"] for call in api_calls
                )
                task_name = _api_task_name(api_calls)
                if task_name == "LLM API":
                    task_name = _orchestration_agent_name(
                        orchestration_events,
                        task_started_at,
                    ) or task_name
                task = {
                    "ID": task_id,
                    "Name": task_name,
                    "Model": next(
                        (call["Model"] for call in reversed(api_calls) if call["Model"]),
                        None,
                    ),
                    "Timestamp": task_started_at,
                    "Duration_Seconds": task_duration,
                    "Status": _api_task_status(
                        api_calls,
                        successful_calls,
                        task_is_running,
                    ),
                    "Request": next(
                        (call["Payload"] for call in api_calls if call["Payload"]),
                        None,
                    ),
                    "Final_Response": next(
                        (
                            call["Response"]
                            for call in reversed(successful_calls)
                            if call["Response"] is not None
                        ),
                        None,
                    ),
                    "api_calls": api_calls,
                }
                task_records.append(task)
                execution_records.append(
                    {
                        "type": "task",
                        "Timestamp": task_started_at,
                        "ID": task_id,
                        "task": task,
                    }
                )

            for row in tool_rows:
                tool = dict(row)
                execution_records.append(
                    {
                        "type": "tool",
                        "Timestamp": tool["Timestamp"],
                        "ID": tool["ID"],
                        "tool": tool,
                    }
                )
            execution_records.sort(
                key=lambda record: (
                    record["Timestamp"] or "",
                    0 if record["type"] == "task" else 1,
                    record["ID"],
                )
            )
            final_call = next(
                (call for call in reversed(calls) if call["Final_Response"] == 1),
                None,
            )
            durations = [call["Duration"] for call in calls if call["Duration"] is not None]
            result_interactives.append({
                "ID": interaction_id,
                "Created_At": calls[0]["Timestamp"],
                "Response_Status": "Final" if final_call else "Not_Final",
                "Duration_Seconds": sum(durations) if durations else None,
                "Payload": next((call["Payload"] for call in calls if call["Payload"]), None),
                "Interaction_Prompt": _clean_user_message(
                    run_prompt or calls[0]["Interaction_Prompt"]
                ),
                "Actual_Response": final_call["Response"] if final_call else None,
                "orchestration_events": orchestration_events,
                "iterations": [
                    {
                        "ID": iteration_id,
                        "api_calls": api_calls,
                    }
                    for iteration_id, api_calls in iteration_groups.items()
                ],
                "tasks": task_records,
                "execution_records": execution_records,
            })

        return {
            "conversation": dict(conv),
            "interactives": result_interactives,
        }

__all__ = [
    "get_conversations",
    "get_conversation_details",
]
