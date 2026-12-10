import json

import pytest

from backend import launch_app
from backend.agent.brain_langchain.api_manager import sqlite_logger
from backend.api.routes.database import get_system_stats


def test_launcher_reuses_running_services_and_checks_frontend_proxy(monkeypatch):
    endpoints = []

    def backend_ready(host=launch_app.LOOPBACK, port=launch_app.API_PORT):
        endpoints.append((host, port))
        return True

    monkeypatch.setattr(launch_app, "backend_ready", backend_ready)
    monkeypatch.setattr(launch_app, "frontend_ready", lambda: True)
    monkeypatch.setattr(launch_app, "_http_body", lambda *args: b'{"conversations_count": 0}')

    def unexpected_start(*args):
        pytest.fail("Launching twice would create a duplicate service")

    monkeypatch.setattr(launch_app, "_start_service", unexpected_start)

    assert launch_app.main() == 0
    assert endpoints == [("127.0.0.1", 8000), ("127.0.0.1", 5173)]


def test_launcher_rejects_an_unrelated_server_on_the_api_port(monkeypatch, capsys):
    spec = {"info": {"title": "Something else"}, "paths": {"/api/chat": {}}}
    monkeypatch.setattr(launch_app, "_http_body", lambda *args: json.dumps(spec).encode())
    monkeypatch.setattr(launch_app, "_port_open", lambda port: True)
    monkeypatch.setattr(launch_app, "wait_until_ready", lambda probe, seconds: probe())

    assert launch_app.main() == 1
    assert "Port 8000 is occupied" in capsys.readouterr().err


def test_dashboard_uses_same_relative_database_as_conversations(monkeypatch, tmp_path):
    database_home = tmp_path / "database_home"
    database_home.mkdir()
    launch_dir = tmp_path / "different_cwd"
    launch_dir.mkdir()
    monkeypatch.setattr(sqlite_logger, "__file__", str(database_home / "sqlite_logger.py"))
    monkeypatch.setenv("DB_PATH", "stats.db")
    monkeypatch.chdir(launch_dir)

    assert get_system_stats()["conversations_count"] == 0
    assert (database_home / "stats.db").is_file()
    assert not (launch_dir / "stats.db").exists()
