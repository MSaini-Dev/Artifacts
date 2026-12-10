from backend.agent import orchestrator
from backend.server import run_chat_orchestration


def test_chat_orchestration_passes_current_message_and_history(monkeypatch):
    seen = {}

    def call_orchestrator(prompt, conversation_id=None, history=None, approval_callback=None):
        seen["prompt"] = prompt
        seen["conversation_id"] = conversation_id
        seen["history"] = history
        seen["approval_callback"] = approval_callback
        return "Specialists completed the task."

    monkeypatch.setattr(orchestrator, "call_orchestrator", call_orchestrator)
    history = [
        {"role": "user", "content": "Find the project report."},
        {"role": "assistant", "content": "Which date range?"},
    ]

    result = run_chat_orchestration("Use the last quarter.", history, 42)

    assert result["status"] == "ok"
    assert result["answer"] == "Specialists completed the task."
    assert seen["prompt"] == "Use the last quarter."
    assert seen["conversation_id"] == 42
    assert seen["history"] == history
    assert result["conversation"][-1] == {
        "Type": "Arya",
        "Message": "Specialists completed the task.",
        "Final": True,
    }
    assert seen.get("approval_callback") is None or seen["approval_callback"](None, {}) is False

def test_failed_or_partial_task_is_not_a_successful_chat_response(monkeypatch):
    import asyncio
    import httpx
    from backend.agent.task_answer import TaskAnswer
    from backend.api.app import app
    from backend.api.routes import chat

    monkeypatch.setenv("ARYA_TOKEN_AUTH", "optional")
    monkeypatch.setattr(chat, "get_agent_profile", lambda _: {"id": "assistant"})

    async def run():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 40000))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            for status in ("failed", "partial", "blocked", "completed"):
                monkeypatch.setattr(orchestrator, "call_orchestrator", lambda *_, **__: TaskAnswer(
                    f"Fixture reply for {status}", status, "fixture error" if status != "completed" else None,
                ))
                response = await client.post("/api/chat", json={"mode": "agent", "message": "Fixture request"})
                assert response.status_code == 200
                data = response.json()
                assert data["success"] is (status == "completed")
                assert data["task_status"] == status
                assert data["response"] == f"Fixture reply for {status}"

    asyncio.run(run())


def test_brain_uses_configured_provider_without_public_internet_probe(monkeypatch):
    from importlib import import_module
    import socket

    module = import_module("backend.agent.brain_langchain.api_manager.call_api")
    result = {"success": True, "response": "loopback fixture"}
    calls = []

    def record(**kwargs):
        calls.append(kwargs)
        return result

    def no_tcp(*args, **kwargs):
        raise AssertionError("call_api must not probe a public DNS server")

    monkeypatch.setattr(socket, "create_connection", no_tcp)
    monkeypatch.setattr(module, "api_caller", record)
    assert module.call_api("Check fixture", provider="local") is result
    assert calls[0]["target_provider"] == "local"
