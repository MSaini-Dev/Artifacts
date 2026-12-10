from pathlib import Path
from types import SimpleNamespace

from backend.agent.orchestrator import _requires_approval
from backend.tools import features, file_ops


def test_create_directory_creates_nested_home_folder_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    target = tmp_path / "Desktop" / "Created_by_Arya"

    created = file_ops.create_directory(str(target))
    already_exists = file_ops.create_directory(str(target))

    assert created["success"] is True
    assert created["created"] is True
    assert target.is_dir()
    assert already_exists["success"] is True
    assert already_exists["created"] is False


def test_create_directory_rejects_paths_outside_allowed_roots(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    target = tmp_path.parent / f"outside-{tmp_path.name}"

    result = file_ops.create_directory(str(target))

    assert result["success"] is False
    assert "inside the project workspace or the user's home directory" in result["error"]
    assert not target.exists()


def test_directory_tool_is_discovered_and_does_not_enable_shell_execution():
    discovered = features._discover_tools()

    assert discovered["create_directory"]["module"] == "backend.tools.file_ops"
    assert _requires_approval(SimpleNamespace(name="create_directory")) is False
    assert _requires_approval(SimpleNamespace(name="execute_command")) is True
