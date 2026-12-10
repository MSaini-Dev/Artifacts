"""Chat API endpoints."""

import logging
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..shared import (
    AIMessage,
    Any,
    BrainChatModel,
    Dict,
    HTTPException,
    HumanMessage,
    List,
    _clean_user_message,
    _extract_user_text,
    _load_api_call_interactions,
    _looks_like_tool_call,
    call_agent,
    conversation_scope,
    create_conversation,
    get_agent_profile,
    get_db_connection,
    get_langchain_tools,
    init_logging_schema,
    interactive_scope,
    time,
    update_conversation,
    update_interactive,
)

from ..schemas import (
    ChatRequest,
)


router = APIRouter()
logger = logging.getLogger(__name__)


class ChatSpeechRequest(BaseModel):
    reply: str = Field(min_length=1, max_length=100_000)
    engine: Literal["piper", "coqui"] = "piper"
    voice: str = Field(default="", max_length=160)
    language: str = Field(default="", max_length=32)


@router.get("/api/chat/speech/voices")
def handle_chat_voices(engine: Literal["piper", "coqui"] = "piper"):
    from backend.chat_speech import list_chat_voices

    try:
        return list_chat_voices(engine)
    except Exception as error:
        logger.exception("Could not list %s voices", engine)
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.post("/api/chat/speech")
def handle_chat_speech(req: ChatSpeechRequest):
    from backend.chat_speech import synthesize_chat_reply

    try:
        return synthesize_chat_reply(req.reply, req.engine, req.voice, req.language)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        logger.exception("Chat synthesis failed for %s", req.engine)
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.post("/api/chat")
def handle_chat_message(req: ChatRequest):
    """Run interactive chat with history retention in the active conversation."""
    start_time = time.perf_counter()
    try:
        init_logging_schema()
        conv_id = req.conversation_id

        # Validate or create conversation
        with get_db_connection() as conn:
            if conv_id:
                exists = conn.execute("SELECT ID, Title FROM Conversation WHERE ID = ?", (conv_id,)).fetchone()
                if not exists:
                    conv_id = None

            if not conv_id:
                title = (req.message[:50] if req.message else "New Chat").strip()
                conv_id = create_conversation(title=title)
            else:
                row = conn.execute("SELECT Title FROM Conversation WHERE ID = ?", (conv_id,)).fetchone()
                if row and (row["Title"] in ("New Chat", "Untitled Conversation") or not row["Title"]):
                    title = (req.message[:50] if req.message else "New Chat").strip()
                    update_conversation(conversation_id=conv_id, title=title)

        # Retrieve prior turns for this specific conversation to retain context
        history = []
        with get_db_connection() as conn:
            for calls in _load_api_call_interactions(conn, conv_id):
                payload = next((call["Payload"] for call in calls if call["Payload"]), None)
                final_call = next(
                    (call for call in reversed(calls) if call["Final_Response"] == 1),
                    None,
                )
                if not final_call:
                    final_call = next(
                        (
                            call for call in reversed(calls)
                            if call["Response"]
                            and call["Request_Status"] == "Success"
                            and not _looks_like_tool_call(call["Response"])
                        ),
                        None,
                    )
                u_text = _extract_user_text(payload) or _clean_user_message(
                    calls[0]["Interaction_Prompt"]
                )
                a_text = final_call["Response"] if final_call else None
                if u_text:
                    history.append({"role": "user", "content": u_text})
                if a_text:
                    history.append({"role": "assistant", "content": a_text})

        agent_profile = None
        if req.mode == "agent":
            agent_id = req.agent_id or "assistant"
            agent_profile = get_agent_profile(agent_id)
            if agent_profile is None:
                raise HTTPException(status_code=404, detail=f"Agent profile '{agent_id}' was not found.")

        request_payload = {
            "user_prompt": req.message,
            "mode": req.mode,
            "agent_id": agent_profile["id"] if agent_profile else None,
            "temperature": req.temperature,
            "max_turns": req.max_turns,
            "conversation_id": conv_id,
            "messages": history + [{"role": "user", "content": req.message}],
        }

        if req.mode == "agent" and agent_profile["id"] == "assistant":
            orchestration_result = run_chat_orchestration(req.message, history, conv_id)
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            return {
                "success": orchestration_result["status"] == "ok",
                "task_status": orchestration_result["task_status"],
                "response": orchestration_result["answer"],
                "error": orchestration_result.get("error"),
                "conversation": orchestration_result.get("conversation"),
                "duration_ms": duration_ms,
                "mode": "agent",
                "agent_id": agent_profile["id"],
                "conversation_id": conv_id,
            }

        if req.mode == "direct":
            with conversation_scope(conversation_id=conv_id):
                with interactive_scope(conversation_id=conv_id, payload=request_payload) as inter_id:
                    lc_msgs = []
                    for h in history:
                        if h["role"] == "user":
                            lc_msgs.append(HumanMessage(content=h["content"]))
                        elif h["role"] == "assistant":
                            lc_msgs.append(AIMessage(content=h["content"]))
                    lc_msgs.append(HumanMessage(content=req.message))

                    try:
                        model = BrainChatModel(temperature=req.temperature)
                        resp = model.invoke(lc_msgs)
                    except Exception:
                        update_interactive(
                            interactive_id=inter_id,
                            response_status="Not_Final",
                            duration_seconds=time.perf_counter() - start_time,
                        )
                        raise
                    content = resp.content if hasattr(resp, "content") else str(resp)
                    update_interactive(
                        interactive_id=inter_id,
                        response_status="Final",
                        duration_seconds=time.perf_counter() - start_time,
                    )

                    duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
                    additional = getattr(resp, "additional_kwargs", {}) or {}
                    return {
                        "success": True,
                        "response": content,
                        "duration_ms": duration_ms,
                        "conversation_id": conv_id,
                        "chosen": {
                            "provider": additional.get("provider"),
                            "model": additional.get("model"),
                            "key_name": additional.get("key_name"),
                        },
                        "total_attempts": additional.get("total_attempts", 1),
                        "tool_calls": getattr(resp, "tool_calls", None) or [],
                        "mode": "direct",
                    }
        else:
            available_tools = get_langchain_tools(force_reload=True)
            selected_tool_names = agent_profile["tool_names"]
            if selected_tool_names == ["*"]:
                agent_tools = available_tools
            else:
                available_by_name = {tool.name: tool for tool in available_tools}
                missing_tools = [
                    name for name in selected_tool_names if name not in available_by_name
                ]
                if missing_tools:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            "Selected tool(s) are not currently enabled or available: "
                            + ", ".join(missing_tools)
                        ),
                    )
                agent_tools = [
                    available_by_name[name] for name in selected_tool_names
                ]

            result_text = call_agent(
                user_prompt=req.message,
                tools=agent_tools,
                max_turns=req.max_turns,
                temperature=req.temperature,
                verbose=False,
                conversation_id=conv_id,
                history=history,
                log_payload=request_payload,
                process_started_at=start_time,
                system_prompt_override=agent_profile["system_prompt"],
            )
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            return {
                "success": True,
                "response": result_text,
                "duration_ms": duration_ms,
                "mode": "agent",
                "agent_id": agent_profile["id"],
                "conversation_id": conv_id,
            }
    except Exception as e:
        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return {
            "success": False,
            "response": None,
            "error": str(e),
            "duration_ms": duration_ms,
        }


def run_chat_orchestration(
    message: str,
    history: List[Dict[str, str]],
    conversation_id: int,
) -> Dict[str, Any]:
    """Route Arya's request through scoped specialist agents."""
    from backend.agent.orchestrator import call_orchestrator

    communication = [
        {
            "Type": "User" if item.get("role") == "user" else "Arya",
            "Message": item["content"],
        }
        for item in history[-12:]
        if item.get("role") in {"user", "assistant"}
        and isinstance(item.get("content"), str)
    ]
    if not communication or communication[-1].get("Type") != "User" or communication[-1].get("Message") != message:
        communication.append({"Type": "User", "Message": message})

    try:
        answer = call_orchestrator(
            message,
            conversation_id=conversation_id,
            history=history,
        )
    except Exception as exc:
        return {
            "status": "error",
            "task_status": "failed",
            "error": str(exc),
            "answer": str(exc),
            "failures": [{"error": str(exc)}],
            "conversation": communication,
        }

    communication.append({"Type": "Arya", "Message": answer, "Final": True})
    task_status = getattr(answer, "status", "completed")
    return {
        "status": "ok" if task_status == "completed" else "error",
        "task_status": task_status,
        "error": getattr(answer, "error", None),
        "answer": answer,
        "conversation": communication,
    }

__all__ = [
    "handle_chat_message",
    "run_chat_orchestration",
]
