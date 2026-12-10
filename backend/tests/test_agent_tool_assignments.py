import sqlite3

import pytest

from backend.agent import agent_profiles


def test_tool_assignments_update_profiles_and_remove_deleted_tools(tmp_path, monkeypatch):
    database_path = tmp_path / "profiles.db"

    def connect():
        connection = sqlite3.connect(database_path)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(agent_profiles, "get_db_connection", connect)
    monkeypatch.setattr(
        agent_profiles,
        "load_registry",
        lambda force=False: {
            "tools": {
                "google_tool": {"status": "valid", "enabled": True},
                "local_tool": {"status": "valid", "enabled": True},
            }
        },
    )

    agent_profiles.ensure_agent_profile_schema()
    custom = agent_profiles.save_agent_profile(
        {
            "name": "Custom agent",
            "description": "",
            "system_prompt": "You write code.",
            "tool_names": ["local_tool"],
            "profile_photo": None,
        }
    )
    profiles = agent_profiles.set_tool_agent_assignments(
        "google_tool",
        [custom["id"], "google_cloud"],
    )
    by_id = {profile["id"]: profile for profile in profiles}

    assert by_id["assistant"]["tool_names"] == []
    assert "google_tool" in by_id[custom["id"]]["tool_names"]
    assert "google_tool" in by_id["google_cloud"]["tool_names"]
    with pytest.raises(ValueError, match="tool-less"):
        agent_profiles.set_tool_agent_assignments("google_tool", ["assistant"])

    agent_profiles.remove_tool_from_agent_profiles("google_tool")
    profiles_after_delete = {profile["id"]: profile for profile in agent_profiles.list_agent_profiles()}
    assert "google_tool" not in profiles_after_delete[custom["id"]]["tool_names"]
    assert "google_tool" not in profiles_after_delete["google_cloud"]["tool_names"]


def test_builtin_profiles_keep_tools_scoped_and_migrate_assistant_wildcard(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "scoped_profiles.db"

    def connect():
        connection = sqlite3.connect(database_path)
        connection.row_factory = sqlite3.Row
        return connection

    registry = {
        "tools": {
            "read_file": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.file_ops",
            },
            "write_file": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.file_ops",
            },
            "replace_in_file": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.file_ops",
            },
            "execute_command": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.execute_command",
            },
            "create_directory": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.file_ops",
            },
            "read_project_file": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.self_update",
            },
            "search_project_code": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.self_update",
            },
            "write_project_file": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.self_update",
            },
            "replace_project_text": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.self_update",
            },
            "list_project_files": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.self_update",
            },
            "run_project_command": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.self_update",
            },
            "dense_web_search": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.dense_web_search",
            },
            "send_email": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.google_workspace",
            },
            "get_drive_service": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.google_workspace",
            },
            "disabled_search": {
                "status": "valid",
                "enabled": False,
                "module": "backend.tools.dense_web_search",
            },
        }
    }
    monkeypatch.setattr(agent_profiles, "get_db_connection", connect)
    monkeypatch.setattr(agent_profiles, "load_registry", lambda force=False: registry)

    agent_profiles.ensure_agent_profile_schema()
    profiles = {profile["id"]: profile for profile in agent_profiles.list_agent_profiles()}

    assert profiles["assistant"]["tool_names"] == []
    assert set(profiles["machine"]["tool_names"]) == {
        "read_file",
        "execute_command",
        "create_directory",
    }
    assert set(profiles["self_update"]["tool_names"]) == {
        "read_project_file",
        "search_project_code",
        "write_project_file",
        "replace_project_text",
        "list_project_files",
        "run_project_command",
    }
    assert profiles["web_researcher"]["tool_names"] == ["dense_web_search"]
    assert profiles["google_cloud"]["tool_names"] == ["send_email"]
    with pytest.raises(ValueError, match="host-operation tools"):
        agent_profiles.set_tool_agent_assignments("write_file", ["machine"])
    with pytest.raises(ValueError, match="repository-scoped tools"):
        agent_profiles.set_tool_agent_assignments("read_file", ["self_update"])

    with connect() as connection:
        connection.execute(
            "UPDATE Agent_Profile SET Tool_Names = ? WHERE ID = ?",
            ('["*"]', "assistant"),
        )
    agent_profiles.ensure_agent_profile_schema()
    assert agent_profiles.get_agent_profile("assistant")["tool_names"] == []


def test_existing_coder_profile_migrates_to_machine_and_receives_safe_tools(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "machine_profile_migration.db"

    def connect():
        connection = sqlite3.connect(database_path)
        connection.row_factory = sqlite3.Row
        return connection

    registry = {
        "tools": {
            "read_file": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.file_ops",
            },
            "write_file": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.file_ops",
            },
            "replace_in_file": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.file_ops",
            },
            "execute_command": {
                "status": "valid",
                "enabled": True,
                "module": "backend.tools.execute_command",
            },
        }
    }
    monkeypatch.setattr(agent_profiles, "get_db_connection", connect)
    monkeypatch.setattr(agent_profiles, "load_registry", lambda force=False: registry)

    agent_profiles.ensure_agent_profile_schema()
    with connect() as connection:
        connection.execute(
            """
            UPDATE Agent_Profile
            SET ID = ?, Name = ?, System_Prompt = ?, Tool_Names = ?
            WHERE ID = ?
            """,
            (
                "coder",
                "Coder",
                "Legacy coding instructions.",
                '["read_file", "write_file", "replace_in_file", "execute_command"]',
                "machine",
            ),
        )

    registry["tools"]["create_directory"] = {
        "status": "valid",
        "enabled": True,
        "module": "backend.tools.file_ops",
    }
    agent_profiles.ensure_agent_profile_schema()
    machine = agent_profiles.get_agent_profile("machine")

    assert machine["name"] == "Machine"
    assert "create_directory" in machine["tool_names"]
    assert "write_file" not in machine["tool_names"]
    assert "replace_in_file" not in machine["tool_names"]
    assert machine["system_prompt"] == agent_profiles.DEFAULT_MACHINE_SYSTEM_PROMPT
    assert agent_profiles.get_agent_profile("coder")["id"] == "machine"
