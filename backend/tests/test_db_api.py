"""Offline coverage for the SQLite-backed router and its public entry points."""

import os

import pytest
import requests

from backend.agent.brain_langchain import BrainChatModel
from backend.agent.brain_langchain.api_manager.api_caller import api_caller
from backend.agent.brain_langchain.api_manager.db_updater import get_connection, seed_default_data
from backend.agent.brain_langchain.brain import brain


def test_database_initialization(provider_post):
    path = os.environ["DB_PATH"]
    seed_default_data(path)
    with get_connection(path) as conn:
        for table in ("providers", "models", "api_keys"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] > 0


def test_api_caller_direct(provider_post):
    result = api_caller({"user_prompt": "What is 10 + 5?"})
    assert result["success"], result["error"]
    assert result["response"] == "15"
    assert result["chosen"]["provider"] == "groq"
    assert result["total_attempts"] == 1


def test_brain_function(provider_post):
    result = brain(system_prompt="Answer briefly.", user_prompt="What is 10 + 5?")
    assert result["api_success"], result["error_message"]
    assert result["api_response"] == "15"


def test_langchain_wrapper(provider_post):
    message = BrainChatModel(temperature=0).invoke("What is 10 + 5?")
    assert message.content == "15"
    assert message.additional_kwargs["provider"] == "groq"


def test_provider_connection_failure(provider_post):
    provider_post.side_effect = requests.ConnectionError("provider unreachable")
    result = api_caller({"user_prompt": "hello"})
    assert result["success"] is False
    assert result["chosen"] is None
    assert result["total_attempts"] == 1
    assert "failed" in result["error"].lower()
    with get_connection(os.environ["DB_PATH"]) as conn:
        row = conn.execute("SELECT Request_Status, Response FROM API_Call_Log").fetchone()
        assert row["Request_Status"] == "Failed"
        assert "provider unreachable" in row["Response"]


def test_brain_connection_failure(provider_post):
    provider_post.side_effect = requests.ConnectionError("provider unreachable")
    response = brain(system_prompt="Answer briefly.", user_prompt="hello")
    assert response["api_success"] is False
    assert "All API attempts failed" in response["error_message"]


def test_wrapper_connection_failure(provider_post):
    provider_post.side_effect = requests.ConnectionError("provider unreachable")
    with pytest.raises(ValueError, match="1 attempt"):
        BrainChatModel().invoke("hello")


def test_sqlite_logging_system(provider_post):
    assert api_caller({"user_prompt": "hello"})["success"]
    with get_connection(os.environ["DB_PATH"]) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        expected_tables = ["Conversation", "API_Call_Log"]
        for tbl in expected_tables:
            assert tbl in tables, f"Expected logging table '{tbl}' was not found in DB!"
        obsolete_tables = ["Interactive", "Iteration", "Find_Best_API", "Decide", "Wait"]
        for tbl in obsolete_tables:
            assert tbl not in tables, f"Obsolete logging table '{tbl}' was not removed!"
        assert "reponses" not in tables, "Obsolete 'reponses' table was not removed!"

        last_conv = conn.execute("SELECT * FROM Conversation ORDER BY ID DESC LIMIT 1").fetchone()
        assert last_conv is not None, "No Conversation record found!"
        print(f"  Conversation ID: {last_conv['ID']} | Title: {last_conv['Title']}")

        last_call = conn.execute(
            "SELECT * FROM API_Call_Log WHERE Conversation_Id = ? ORDER BY API_Call_Id DESC LIMIT 1",
            (last_conv["ID"],)
        ).fetchone()
        assert last_call is not None, "No API call was recorded for Conversation!"
        assert last_call["Request_Status"] in ("Failed", "Success")
        print(
            f"  API Call ID: {last_call['API_Call_Id']} | Interaction: "
            f"{last_call['Interaction_Id']} | Iteration: {last_call['Iteration_Id']} | "
            f"Status: {last_call['Request_Status']}"
        )

        # Ensure no api_caller.log file was created in api_manager directory
        log_file_path = os.path.join(os.path.dirname(os.environ["DB_PATH"]), "api_caller.log")
        assert not os.path.exists(log_file_path), f"api_caller.log should not exist at {log_file_path}!"


def test_direct_chat_endpoint_with_restricted_egress(provider_post, monkeypatch):
    import socket
    from fastapi.testclient import TestClient
    from backend.server import app

    def blocked_connection(*args, **kwargs):
        raise OSError("external TCP connections disabled")

    monkeypatch.setattr(socket, "create_connection", blocked_connection)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post("/api/chat", json={"message": "What is 10 + 5?", "mode": "direct"})
    response.raise_for_status()
    body = response.json()
    assert body["success"], body.get("error")
    assert body["response"] == "15"
    assert body["chosen"]["provider"] == "groq"
    provider_post.assert_called_once()
