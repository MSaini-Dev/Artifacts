"""Durable specialist checkpoints and planner run snapshots."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from backend.agent.brain_langchain.api_manager.sqlite_logger import (
    get_db_connection,
    resolve_db_path,
)


def _connect(db_path: Optional[str] = None) -> sqlite3.Connection:
    resolved = resolve_db_path(db_path)
    Path(resolved).parent.mkdir(parents=True, exist_ok=True)
    connection = get_db_connection(resolved)
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS Agent_Specialist_Checkpoint (
            run_id TEXT NOT NULL,
            step_id TEXT NOT NULL,
            conversation_id INTEGER,
            resume_scope TEXT NOT NULL,
            agent_id TEXT NOT NULL,
            request TEXT NOT NULL,
            state_json TEXT NOT NULL,
            status TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (run_id, step_id)
        );
        CREATE INDEX IF NOT EXISTS idx_agent_checkpoint_conversation
            ON Agent_Specialist_Checkpoint(
                conversation_id, resume_scope, status, updated_at
            );
        CREATE TABLE IF NOT EXISTS Agent_Run_State (
            run_id TEXT PRIMARY KEY,
            conversation_id INTEGER,
            goal TEXT NOT NULL,
            state_json TEXT NOT NULL,
            status TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    return connection


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_specialist_checkpoint(
    *,
    run_id: str,
    step_id: str,
    conversation_id: Optional[int],
    resume_scope: str,
    agent_id: str,
    request: str,
    state: Dict[str, Any],
    status: str,
    db_path: Optional[str] = None,
) -> None:
    if status not in {"running", "awaiting_tools", "paused", "completed", "failed", "blocked"}:
        raise ValueError(f"Unsupported checkpoint status: {status}")
    connection = _connect(db_path)
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO Agent_Specialist_Checkpoint (
                    run_id, step_id, conversation_id, resume_scope, agent_id,
                    request, state_json, status, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, step_id) DO UPDATE SET
                    conversation_id = excluded.conversation_id,
                    resume_scope = excluded.resume_scope,
                    agent_id = excluded.agent_id,
                    request = excluded.request,
                    state_json = excluded.state_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    run_id,
                    step_id,
                    conversation_id,
                    resume_scope,
                    agent_id,
                    request,
                    json.dumps(state, ensure_ascii=False, default=str),
                    status,
                    _now(),
                ),
            )
    finally:
        connection.close()


def _checkpoint_from_row(row: sqlite3.Row) -> Dict[str, Any]:
    checkpoint = dict(row)
    checkpoint["state"] = json.loads(checkpoint.pop("state_json"))
    return checkpoint


def load_specialist_checkpoint(
    run_id: str,
    step_id: str,
    *,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    connection = _connect(db_path)
    try:
        row = connection.execute(
            """
            SELECT run_id, step_id, conversation_id, resume_scope, agent_id,
                   request, state_json, status, updated_at
            FROM Agent_Specialist_Checkpoint
            WHERE run_id = ? AND step_id = ?
            """,
            (run_id, step_id),
        ).fetchone()
        return _checkpoint_from_row(row) if row else None
    finally:
        connection.close()


def load_latest_resumable_conversation_checkpoint(
    conversation_id: int,
    *,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    connection = _connect(db_path)
    try:
        rows = connection.execute(
            """
            SELECT run_id, step_id, conversation_id, resume_scope, agent_id,
                   request, state_json, status, updated_at
            FROM Agent_Specialist_Checkpoint
            WHERE conversation_id = ?
              AND resume_scope = 'conversation'
              AND status IN ('running', 'paused', 'failed', 'blocked')
            ORDER BY updated_at DESC
            """,
            (conversation_id,),
        ).fetchall()
        for row in rows:
            checkpoint = _checkpoint_from_row(row)
            if not checkpoint["state"].get("pending_tool_calls"):
                return checkpoint
        return None
    finally:
        connection.close()


def save_run_state(
    *,
    run_id: str,
    conversation_id: Optional[int],
    goal: str,
    blackboard: Dict[str, Any],
    task_graph: Optional[Dict[str, Any]],
    status: str,
    db_path: Optional[str] = None,
) -> None:
    state = {"blackboard": blackboard, "task_graph": task_graph}
    connection = _connect(db_path)
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO Agent_Run_State (
                    run_id, conversation_id, goal, state_json, status, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    conversation_id = excluded.conversation_id,
                    goal = excluded.goal,
                    state_json = excluded.state_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    run_id,
                    conversation_id,
                    goal,
                    json.dumps(state, ensure_ascii=False, default=str),
                    status,
                    _now(),
                ),
            )
    finally:
        connection.close()


def load_run_state(
    run_id: str,
    *,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    connection = _connect(db_path)
    try:
        row = connection.execute(
            """
            SELECT run_id, conversation_id, goal, state_json, status, updated_at
            FROM Agent_Run_State
            WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["state"] = json.loads(result.pop("state_json"))
        return result
    finally:
        connection.close()
