"""Conversations API endpoints."""

from fastapi import APIRouter

from ..shared import (
    HTTPException,
    Optional,
    WebSocket,
    WebSocketDisconnect,
    _clean_user_message,
    _extract_user_text,
    _load_api_call_interactions,
    _looks_like_tool_call,
    create_conversation,
    get_db_connection,
    hmac,
    init_logging_schema,
    ipaddress,
    json,
    os,
    register_client,
    unregister_client,
    update_conversation,
)

from ..schemas import (
    ConversationCreate,
    ConversationUpdate,
)


router = APIRouter()

@router.get("/api/conversations")
def list_conversations():
    """List all conversations ordered by recent activity, with turn count."""
    init_logging_schema()
    with get_db_connection() as conn:
        rows = conn.execute("""
            SELECT c.ID, c.Title, c.Created_At, c.Updated_At,
                   COUNT(DISTINCT l.Interaction_Id) AS message_count
            FROM Conversation c
            LEFT JOIN API_Call_Log l ON l.Conversation_Id = c.ID
            GROUP BY c.ID
            ORDER BY c.Updated_At DESC, c.ID DESC
        """).fetchall()
        return [dict(r) for r in rows]


@router.post("/api/conversations")
def create_new_conversation(req: Optional[ConversationCreate] = None):
    """Create an isolated new conversation."""
    init_logging_schema()
    title = (req.title if req and req.title else "New Chat").strip()
    cid = create_conversation(title=title)
    return {"id": cid, "title": title}


@router.get("/api/conversations/{conv_id}/messages")
def get_conversation_messages(conv_id: int):
    """Get all past turns for an isolated conversation."""
    init_logging_schema()
    with get_db_connection() as conn:
        conv = conn.execute("SELECT * FROM Conversation WHERE ID = ?", (conv_id,)).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")

        messages = []
        for calls in _load_api_call_interactions(conn, conv_id):
            first_payload = next((call["Payload"] for call in calls if call["Payload"]), None)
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
            interaction_id = calls[0]["Interaction_Id"]
            created_at = calls[0]["Timestamp"]
            # Provider payloads retain the structured messages; prefer their last
            # user message over Interaction_Prompt, which older versions stored
            # as a flattened User:/Assistant: transcript.
            u_text = _extract_user_text(first_payload) or _clean_user_message(
                calls[0]["Interaction_Prompt"]
            )
            tool_activity = [
                dict(tool)
                for tool in conn.execute(
                    """
                    SELECT *
                    FROM Tool_Execution
                    WHERE Conversation_Id = ? AND Interaction_Id = ?
                    ORDER BY ID
                    """,
                    (conv_id, interaction_id),
                ).fetchall()
            ]
            if u_text:
                messages.append({
                    "id": f"u_{interaction_id}",
                    "role": "user",
                    "content": u_text,
                    "created_at": created_at,
                    "interactive_id": interaction_id,
                })
            if final_call and final_call["Response"]:
                messages.append({
                    "id": f"a_{interaction_id}",
                    "role": "assistant",
                    "content": final_call["Response"],
                    "created_at": final_call["Timestamp"],
                    "interactive_id": interaction_id,
                    "status": "Final",
                    "tool_activity": tool_activity,
                })

        return {
            "conversation": dict(conv),
            "messages": messages,
        }


@router.get("/api/conversations/{conv_id}/activity")
def get_conversation_activity(conv_id: int, after_interaction_id: int = 0):
    """Return tool executions for the latest interaction newer than the caller's baseline."""
    with get_db_connection() as conn:
        conversation = conn.execute(
            "SELECT Next_Interaction_Id FROM Conversation WHERE ID = ?",
            (conv_id,),
        ).fetchone()
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")

        interaction_id = int(conversation["Next_Interaction_Id"]) - 1
        if interaction_id <= after_interaction_id:
            return {"interaction_id": None, "tools": [], "assistant_updates": []}

        tools = conn.execute(
            """
            SELECT *
            FROM Tool_Execution
            WHERE Conversation_Id = ? AND Interaction_Id = ?
            ORDER BY ID
            """,
            (conv_id, interaction_id),
        ).fetchall()
        has_events = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'Orchestration_Event'"
        ).fetchone()
        updates = conn.execute(
            """
            SELECT Payload FROM Orchestration_Event
            WHERE Conversation_Id = ? AND Interaction_Id = ? AND Event_Type = 'assistant_update'
            ORDER BY ID
            """,
            (conv_id, interaction_id),
        ).fetchall() if has_events else []
        return {
            "interaction_id": interaction_id,
            "tools": [dict(tool) for tool in tools],
            "assistant_updates": [json.loads(row["Payload"]) for row in updates],
        }


@router.get("/api/conversations/{conv_id}/interactions/{interaction_id}/events")
def get_interaction_orchestration_events(conv_id: int, interaction_id: int):
    """Return saved orchestration events so a past flow can be replayed."""
    init_logging_schema()
    with get_db_connection() as conn:
        conversation = conn.execute(
            "SELECT ID FROM Conversation WHERE ID = ?",
            (conv_id,),
        ).fetchone()
        if not conversation:
            raise HTTPException(status_code=404, detail="Conversation not found")

        interaction = conn.execute(
            """
            SELECT 1 FROM API_Call_Log
            WHERE Conversation_Id = ? AND Interaction_Id = ?
            LIMIT 1
            """,
            (conv_id, interaction_id),
        ).fetchone()
        if not interaction:
            raise HTTPException(status_code=404, detail="Interaction not found")

        rows = conn.execute(
            """
            SELECT Payload FROM Orchestration_Event
            WHERE Conversation_Id = ?
              AND Interaction_Id = ?
              AND Event_Type = 'orchestration_event'
            ORDER BY ID
            """,
            (conv_id, interaction_id),
        ).fetchall()
        return {
            "interaction_id": interaction_id,
            "events": [json.loads(row["Payload"]) for row in rows],
        }


@router.websocket("/ws/conversations/{conv_id}/activity")
async def stream_conversation_activity(
    websocket: WebSocket,
    conv_id: int,
    after_interaction_id: int = 0,
):
    """Push tool execution changes to a chat client over a persistent socket."""
    client_host = websocket.client.host if websocket.client else ""
    try:
        is_loopback = ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        is_loopback = False

    if not is_loopback:
        expected_token = os.environ.get("MESH_AGENT_TOKEN", "")
        supplied_token = websocket.headers.get("X-Mesh-Agent-Token", "")
        if not expected_token or not supplied_token or not hmac.compare_digest(
            supplied_token, expected_token
        ):
            await websocket.close(code=4403)
            return

    with get_db_connection() as conn:
        conversation = conn.execute(
            "SELECT Next_Interaction_Id FROM Conversation WHERE ID = ?",
            (conv_id,),
        ).fetchone()
    if not conversation:
        await websocket.close(code=4404)
        return

    await websocket.accept()
    await register_client(conv_id, websocket)
    try:
        # Re-read after subscribing so progress emitted while the socket was
        # connecting is included in the snapshot instead of being missed.
        with get_db_connection() as conn:
            latest_conversation = conn.execute(
                "SELECT Next_Interaction_Id FROM Conversation WHERE ID = ?",
                (conv_id,),
            ).fetchone()
        interaction_id = int(latest_conversation["Next_Interaction_Id"]) - 1 if latest_conversation else 0
        if interaction_id > after_interaction_id:
            with get_db_connection() as conn:
                tools = conn.execute(
                    """
                    SELECT *
                    FROM Tool_Execution
                    WHERE Conversation_Id = ? AND Interaction_Id = ?
                    ORDER BY ID
                    """,
                    (conv_id, interaction_id),
                ).fetchall()
                has_events = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'Orchestration_Event'"
                ).fetchone()
                updates = conn.execute(
                    """
                    SELECT Payload FROM Orchestration_Event
                    WHERE Conversation_Id = ? AND Interaction_Id = ? AND Event_Type = 'assistant_update'
                    ORDER BY ID
                    """,
                    (conv_id, interaction_id),
                ).fetchall() if has_events else []
            await websocket.send_json(
                {
                    "type": "snapshot",
                    "interaction_id": interaction_id,
                    "tools": [dict(tool) for tool in tools],
                    "assistant_updates": [json.loads(row["Payload"]) for row in updates],
                }
            )

        while True:
            message = json.loads(await websocket.receive_text())
            if isinstance(message, dict) and message.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except (json.JSONDecodeError, RuntimeError):
        await websocket.close(code=4400)
    finally:
        await unregister_client(conv_id, websocket)


@router.patch("/api/conversations/{conv_id}")
def rename_conversation(conv_id: int, req: ConversationUpdate):
    """Rename a conversation title."""
    init_logging_schema()
    update_conversation(conversation_id=conv_id, title=req.title)
    return {"success": True, "id": conv_id, "title": req.title}


@router.delete("/api/conversations/{conv_id}")
def delete_conversation(conv_id: int):
    """Delete a conversation and its logged interactions."""
    init_logging_schema()
    with get_db_connection() as conn:
        conn.execute("DELETE FROM Conversation WHERE ID = ?", (conv_id,))
        conn.commit()
    return {"success": True, "id": conv_id}

__all__ = [
    "list_conversations",
    "create_new_conversation",
    "get_conversation_messages",
    "get_conversation_activity",
    "stream_conversation_activity",
    "rename_conversation",
    "delete_conversation",
]
