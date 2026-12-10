from contextlib import closing
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from starlette.websockets import WebSocketDisconnect

from backend.agent.brain_langchain.api_manager.sqlite_logger import get_db_connection
from backend.api.app import create_app
from backend.api.online_auth import ACCESS_COOKIE, LOGIN_LIMIT, REFRESH_COOKIE
from backend.api.routes import chat
from backend.tools import features
from backend.tools.online_policy import WORKSPACE_TOOLS


ORIGIN = "https://arya.example.test"
PASSWORD = "fixture-only-passphrase"
VALID_ORIGIN = {"Origin": ORIGIN}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ARYA_ONLINE_ORIGIN", ORIGIN)
    monkeypatch.setenv("ARYA_ONLINE_PASSWORD", PASSWORD)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "hosted.db"))
    monkeypatch.setattr(features, "REGISTRY_FILE", tmp_path / "tools.json")
    (tmp_path / "index.html").write_text("private app", encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "main.js").write_text("private asset", encoding="utf-8")
    with TestClient(create_app(tmp_path), base_url=ORIGIN, follow_redirects=False) as session:
        yield session


def login(client):
    return client.post("/auth/login", headers=VALID_ORIGIN, data={"password": PASSWORD})


def test_pages_assets_api_and_websocket_are_private(client):
    assert client.get("/").headers["location"] == "/auth/login"
    assert client.get("/unknown", headers={"Accept": "text/html"}).status_code == 303
    for path in ("/assets/main.js", "/openapi.json", "/api/conversations", "/api/stats"):
        assert client.get(path).status_code == 401
    assert client.get("/healthz").json() == {"status": "ok"}
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("wss://arya.example.test/ws/conversations/1/activity", headers=VALID_ORIGIN):
            pytest.fail("An anonymous socket must not connect")

    response = login(client)
    assert response.status_code == 303
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 2
    assert all("HttpOnly" in value and "Secure" in value and "SameSite=strict" in value for value in cookies)
    assert client.get("/").text == "private app"
    assert client.get("/assets/main.js").text == "private asset"
    assert client.get("/api/stats").status_code == 200
    assert set(client.get("/api/tools").json()) == WORKSPACE_TOOLS
    assert client.get("/api/chat/speech/voices").status_code == 404
    assert client.post("/api/chat", json={"message": "test"}).status_code == 403

    with closing(get_db_connection()) as database, database:
        conversation = database.execute("INSERT INTO Conversation (Title) VALUES (?)", ("private",)).lastrowid
    with client.websocket_connect(
        f"wss://arya.example.test/ws/conversations/{conversation}/activity", headers=VALID_ORIGIN
    ) as socket:
        socket.send_json({"type": "ping"})
        assert socket.receive_json() == {"type": "pong"}


def test_refresh_rotates_both_tokens_and_logout_revokes_them(client):
    login(client)
    access = client.cookies[ACCESS_COOKIE]
    refresh = client.cookies[REFRESH_COOKIE]
    assert client.post("/auth/refresh", headers={"Origin": "https://another.example.test"}).status_code == 403
    assert client.post("/auth/refresh", headers=VALID_ORIGIN).status_code == 204
    assert client.cookies[ACCESS_COOKIE] != access
    assert client.cookies[REFRESH_COOKIE] != refresh
    assert client.get("/api/stats", headers={"Cookie": f"{ACCESS_COOKIE}={access}"}).status_code == 401
    assert client.post("/auth/refresh", headers={**VALID_ORIGIN, "Cookie": f"{REFRESH_COOKIE}={refresh}"}).status_code == 401
    new_access = client.cookies[ACCESS_COOKIE]
    assert client.post("/auth/logout", headers=VALID_ORIGIN).status_code == 303
    assert client.get("/api/stats", headers={"Cookie": f"{ACCESS_COOKIE}={new_access}"}).status_code == 401


def test_login_rejects_cross_origin_and_limits_failed_attempts(client):
    assert client.post("/auth/login", data={"password": PASSWORD}).status_code == 403
    for _ in range(LOGIN_LIMIT):
        assert client.post("/auth/login", headers=VALID_ORIGIN, data={"password": "invalid"}).status_code == 401
    assert login(client).status_code == 429


def test_online_chat_and_navigation_refresh(client, monkeypatch):
    class RemoteChat:
        def __init__(self, **kwargs):
            pass

        def invoke(self, messages):
            assert messages[-1].content == "Test cloud chat"
            return AIMessage(content="Cloud chat reply")

    monkeypatch.setattr(chat, "BrainChatModel", RemoteChat)
    login(client)
    response = client.post("/api/chat", headers=VALID_ORIGIN, json={"message": "Test cloud chat", "mode": "direct"})
    assert response.json()["response"] == "Cloud chat reply"
    conversation_id = response.json()["conversation_id"]
    assert client.get(f"/api/conversations/{conversation_id}/messages").status_code == 200

    auth = client.app.state.online_auth
    key, session = next(iter(auth.sessions.items()))
    auth.sessions[key] = replace(session, access_deadline=0)
    assert client.get("/api/stats").status_code == 401
    response = client.get("/", headers={"Accept": "text/html", "Sec-Fetch-Site": "same-origin"})
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert client.get("/").text == "private app"


def test_online_startup_rejects_weak_password(monkeypatch, tmp_path):
    monkeypatch.setenv("ARYA_ONLINE_ORIGIN", ORIGIN)
    monkeypatch.setenv("ARYA_ONLINE_PASSWORD", "short")
    with pytest.raises(RuntimeError, match="passphrase"):
        with TestClient(create_app(tmp_path), base_url=ORIGIN):
            pytest.fail("The app must not start with a weak password")
