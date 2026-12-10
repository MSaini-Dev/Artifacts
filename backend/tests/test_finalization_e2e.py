"""Offline lifecycle checks with real API, storage, and gateway and a scripted model."""

import asyncio
import importlib
import json

import httpx
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from backend.agent.brain_langchain.api_manager.sqlite_logger import get_db_connection
from backend.memory.models import Fact
from backend.memory.extractor import ExtractionResult
from backend.memory.provider import MemoryProvider


def test_chat_handoff_script_gateway_and_memory_reopen(tmp_path, monkeypatch):
    from backend.agent import orchestrator, agent_profiles
    from backend.api.app import app
    from backend.memory import index, provider
    from backend.tools.run_script import run_script

    monkeypatch.setenv("ARYA_ORCH_VERSION", "v1")
    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(tmp_path))
    monkeypatch.setenv("ARYA_TOKEN_AUTH", "optional")
    primary_path = tmp_path / "AryaMemory_Primary"
    test_path = tmp_path / "AryaMemory_Test"
    monkeypatch.setenv("ARYA_MEMORY_VAULT_PATH", str(test_path))
    monkeypatch.setattr(index, "embed", lambda _: [1.0])
    monkeypatch.setattr(index, "embed_batch", lambda values: [[1.0] for _ in values])
    memory = provider.get_memory_provider()
    monkeypatch.setattr(memory.extractor, "extract", lambda _: ExtractionResult(facts=[
        Fact("project", "Fixture outcome", "Project Orbit uses a synthetic test label.", "fixture", None, 0.99)
    ]))

    def drive_find(query: str):
        """Find a named fixture file."""
        assert query == "Orbit"
        return {"status_code": 200, "message": "Found", "data": "fixture-drive-id"}

    builtin_find = StructuredTool.from_function(drive_find)
    script = StructuredTool.from_function(run_script)
    features = importlib.import_module("backend.tools.features")
    monkeypatch.setattr(features, "get_langchain_tools", lambda: [builtin_find, script])
    monkeypatch.setattr(orchestrator, "get_langchain_tools", lambda: [builtin_find, script])
    monkeypatch.setattr(orchestrator, "refresh_tools_registry", lambda: None)
    monkeypatch.setattr(orchestrator, "score_agents", lambda _text, agents: [
        {**agent, "similarity": float(agent["id"] == "google_cloud")} for agent in agents
    ])

    def tool_call(name, args):
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"{name}-call"}])

    class ScriptedBrain:
        def __init__(self, **_):
            self.names = set()
            self.turn = 0

        def bind_tools(self, tools):
            self.names = {tool.name for tool in tools}
            return self

        def invoke(self, messages):
            self.turn += 1
            if "call_agent" in self.names and self.turn == 1:
                return tool_call("call_agent", {"agent_name": "google_cloud", "request": "Find Orbit"})
            if "run_script" in self.names and self.turn == 1:
                return tool_call("run_script", {"code": "print(tool('drive_find', query='Orbit')['data'])"})
            if "run_script" in self.names:
                assert "fixture-drive-id" in messages[-1].content
                return AIMessage(content=json.dumps({
                    "status": "done", "summary": "Found fixture-drive-id",
                    "artifacts": ["fixture-drive-id"], "error": None, "steps_used": 1,
                }))
            assert any("fixture-drive-id" in str(message.content) for message in messages)
            return AIMessage(content="Found fixture-drive-id.")

    monkeypatch.setattr(orchestrator, "BrainChatModel", ScriptedBrain)
    agent_profiles.ensure_agent_profile_schema()
    async def interact():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            response = await client.post("/api/chat", json={"message": "Find Orbit", "mode": "agent"})
            payload = response.json()
            assert response.status_code == 200 and payload["success"], payload.get("error")
            assert payload["response"] == "Found fixture-drive-id."
            conversation = payload["conversation_id"]
            assert any(row["ID"] == conversation for row in (await client.get("/api/conversations")).json())
            return conversation

    conversation = asyncio.run(interact())
    with get_db_connection() as database:
        executions = database.execute(
            "SELECT Name FROM Tool_Execution WHERE Conversation_Id = ?", (conversation,)
        ).fetchall()
        assert {"run_script", "drive_find"} <= {row[0] for row in executions}
        events = database.execute(
            "SELECT Payload FROM Orchestration_Event WHERE Conversation_Id = ?", (conversation,)
        ).fetchall()
        assert any(json.loads(row[0]).get("phase") == "sync_turn" for row in events)
    provider.reset_memory_provider()
    assert provider.get_memory_provider().prefetch("Fixture outcome")
    assert not MemoryProvider(primary_path).prefetch("Fixture outcome")
