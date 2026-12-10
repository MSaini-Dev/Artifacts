from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from backend.agent.orchestrator import _requires_approval
from backend.tools import features, self_update


def test_project_file_tools_are_root_scoped_and_exclude_credentials(tmp_path, monkeypatch):
    root = tmp_path / "arya"
    root.mkdir()
    monkeypatch.setattr(self_update, "PROJECT_ROOT", root)
    (root / "backend").mkdir()
    (root / "backend" / "sample.py").write_text("answer = 42\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=value\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("outside = True\n", encoding="utf-8")

    read_result = self_update.read_project_file("backend/sample.py")
    search_result = self_update.search_project_code("answer")
    outside_read = self_update.read_project_file(str(outside))
    secret_read = self_update.read_project_file(".env")
    outside_write = self_update.write_project_file(str(outside), "modified = True\n")
    secret_write = self_update.write_project_file("credentials.json", "{}")

    assert read_result["success"] is True
    assert read_result["content"] == "answer = 42\n"
    assert search_result["matches"][0]["file_path"] == str(Path("backend") / "sample.py")
    assert outside_read["success"] is False
    assert secret_read["success"] is False
    assert outside_write["success"] is False
    assert secret_write["success"] is False
    assert outside.read_text(encoding="utf-8") == "outside = True\n"


def test_project_tools_edit_and_list_only_supported_source_files(tmp_path, monkeypatch):
    root = tmp_path / "arya"
    root.mkdir()
    monkeypatch.setattr(self_update, "PROJECT_ROOT", root)

    write_result = self_update.write_project_file("backend/new_module.py", "value = 1\n")
    replace_result = self_update.replace_project_text(
        "backend/new_module.py",
        "value = 1",
        "value = 2",
    )
    files_result = self_update.list_project_files()

    assert write_result["success"] is True
    assert replace_result["success"] is True
    assert replace_result["replacements"] == 1
    assert (root / "backend" / "new_module.py").read_text(encoding="utf-8") == "value = 2\n"
    assert str(Path("backend") / "new_module.py") in files_result["files"]
    assert _requires_approval(SimpleNamespace(name="run_project_command")) is False


def test_project_command_runner_allows_validations_and_read_only_git_only(
    tmp_path, monkeypatch
):
    root = tmp_path / "arya"
    root.mkdir()
    monkeypatch.setattr(self_update, "PROJECT_ROOT", root)
    run = Mock(return_value=SimpleNamespace(
        returncode=0,
        stdout="ok",
        stderr="",
    ))
    monkeypatch.setattr(self_update.subprocess, "run", run)

    result = self_update.run_project_command(["python", "-m", "pytest", "-q"])
    denied_git = self_update.run_project_command(["git", "clean", "-fd"])
    denied_machine_command = self_update.run_project_command(["powershell", "Get-Process"])

    assert result["success"] is True
    assert result["working_directory"] == str(root)
    assert run.call_args.kwargs["cwd"] == root
    assert run.call_args.kwargs["shell"] is False
    assert denied_git["success"] is False
    assert denied_machine_command["success"] is False
    run.assert_called_once()


def test_project_tools_are_registered_separately_from_machine_tools():
    discovered = features._discover_tools()

    assert discovered["run_project_command"]["module"] == "backend.tools.self_update"
    assert discovered["search_project_code"]["module"] == "backend.tools.self_update"
    assert discovered["execute_command"]["module"] == "backend.tools.execute_command"
    assert _requires_approval(SimpleNamespace(name="execute_command")) is True
