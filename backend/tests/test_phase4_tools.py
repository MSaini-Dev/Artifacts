from unittest.mock import Mock

import pytest

from backend.tools import google_workspace as workspace


def test_drive_download_returns_partial_with_per_file_failures(monkeypatch, tmp_path):
    calls = []
    drive = Mock()
    drive.files.return_value.get.return_value.execute.return_value = {"size": "12"}
    monkeypatch.setattr(workspace, "_drive", lambda: drive)

    def download(file_id, destination, export_mime_type, max_bytes):
        calls.append(file_id)
        if file_id == "bad":
            raise OSError("download failed")
        path = tmp_path / file_id
        path.write_bytes(b"abc")
        return {"file_id": file_id, "path": str(path)}

    monkeypatch.setattr(workspace, "download_export_drive_file", download)
    result = workspace.drive_download(["one", "bad"], str(tmp_path))
    assert result["status_code"] == 207
    assert [x["file_id"] for x in result["data"]["ok"]] == ["one"]
    assert result["data"]["failed"] == [{"id": "bad", "reason": "download failed"}]
    assert calls == ["one", "bad"]


def test_drive_find_reads_every_page(monkeypatch):
    seen = []

    def search_drive_files(query, page_size, page_token):
        seen.append(page_token)
        return {"files": [{"id": str(len(seen))}], "nextPageToken": "next" if not page_token else ""}

    monkeypatch.setattr(workspace, "search_drive_files", search_drive_files)
    result = workspace.drive_find("report", "folder")
    assert result["status_code"] == 200
    assert [x["id"] for x in result["data"]] == ["1", "2"]
    assert seen == ["", "next"]


def test_batch_deletes_require_confirmation_and_preserve_partial_results(monkeypatch):
    from backend.agent.permissions import authorize_tool_call
    deleted = []

    def delete_drive(file_id, operation, confirm_permanent):
        deleted.append(file_id)
        if file_id == "bad":
            raise RuntimeError("denied")
        return {"success": True, "file_id": file_id}

    monkeypatch.setattr(workspace, "delete_restore_drive_file", delete_drive)
    with pytest.raises(PermissionError, match="permission gateway"):
        workspace.delete_drive_files(["good"], "permanent_delete")
    with authorize_tool_call("delete_drive_files"):
        result = workspace.delete_drive_files(["good", "bad"], "trash")
    assert result["status_code"] == 207
    assert [x["file_id"] for x in result["data"]["ok"]] == ["good"]
    assert result["data"]["failed"][0]["id"] == "bad"


def test_delete_tasks_requires_confirmation(monkeypatch):
    from backend.agent.permissions import authorize_tool_call
    calls = []
    monkeypatch.setattr(workspace, "delete_task", lambda list_id, task_id, confirm_delete: calls.append(task_id) or {"success": True})
    with pytest.raises(PermissionError, match="permission gateway"):
        workspace.delete_tasks("list", ["t1"])
    with authorize_tool_call("delete_tasks"):
        assert workspace.delete_tasks("list", ["t1"])["status_code"] == 200
    assert calls == ["t1"]


def test_task_manager_routes_operations(monkeypatch):
    monkeypatch.setattr(workspace, "list_tasks", lambda tasklist_id: {"list": tasklist_id})
    assert workspace.tasks_manage("list_tasks", tasklist_id="work") == {"list": "work"}


def test_phase4_permissions_scope_deletes_and_download_destination(tmp_path, monkeypatch):
    from backend.agent.permissions import Decision, RiskClass, classify, decide

    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(tmp_path))
    download_risk = classify("drive_download", {"destination_dir": str(tmp_path)})
    assert RiskClass.WRITE in download_risk.classes
    assert decide("drive_download", {"destination_dir": str(tmp_path)}, download_risk)[0] == Decision.ALLOW

    delete_risk = classify("delete_drive_files", {"file_ids": ["f1"]})
    assert RiskClass.DELETE in delete_risk.classes
    assert decide("delete_drive_files", {"file_ids": ["f1"]}, delete_risk)[0] == Decision.ASK


def test_drive_download_rejects_outside_root_and_limits_file_count(tmp_path, monkeypatch):
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(tmp_path))
    with pytest.raises(PermissionError, match="inside an allowed root"):
        workspace.drive_download(["file"], str(tmp_path.parent / "outside"))
    with pytest.raises(ValueError, match="At most"):
        workspace.drive_download(["f"] * (workspace.DRIVE_DOWNLOAD_MAX_FILES + 1), str(tmp_path))


def test_drive_download_enforces_total_size_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(tmp_path))
    monkeypatch.setattr(workspace, "DRIVE_DOWNLOAD_MAX_BYTES", 3)
    drive = Mock()
    drive.files.return_value.get.return_value.execute.return_value = {
        "size": "2"
    }
    monkeypatch.setattr(workspace, "_drive", lambda: drive)

    def download(file_id, destination, export_mime_type, max_bytes):
        path = Path(destination) / file_id
        path.write_bytes(b"ab")
        return {"path": str(path)}

    from pathlib import Path
    monkeypatch.setattr(workspace, "download_export_drive_file", download)
    result = workspace.drive_download(["first", "second"], str(tmp_path))
    assert result["status_code"] == 207
    assert result["data"]["ok"][0]["size_bytes"] == 2
    assert result["data"]["failed"][0]["id"] == "second"
    assert "size limit" in result["data"]["failed"][0]["reason"]


def test_single_download_stops_at_byte_limit_and_removes_partial_file(tmp_path, monkeypatch):
    from googleapiclient import http

    drive = Mock()
    drive.files.return_value.get.return_value.execute.return_value = {
        "id": "f1", "name": "large.pdf", "mimeType": "application/pdf",
    }
    monkeypatch.setattr(workspace, "_drive", lambda: drive)

    class Downloader:
        def __init__(self, target, _request):
            self.target = target

        def next_chunk(self):
            self.target.write(b"12345")
            return None, True

    monkeypatch.setattr(http, "MediaIoBaseDownload", Downloader)
    destination = tmp_path / "large.pdf"
    with pytest.raises(ValueError, match="size limit"):
        workspace.download_export_drive_file("f1", str(destination), max_bytes=3)
    assert not destination.exists()


def test_download_write_risk_creates_undo_snapshot(tmp_path, monkeypatch):
    from backend.agent import tool_gateway
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(tmp_path))
    target = tmp_path / "downloads"
    target.mkdir()
    snapshots = []
    monkeypatch.setattr(tool_gateway, "create_undo_snapshot", lambda run_id, paths: snapshots.append(paths) or ("undo1", None))
    monkeypatch.setattr(tool_gateway, "log_tool_audit", lambda **_kwargs: None)
    class Download:
        name = "drive_download"
        def invoke(self, _args):
            return {"status_code": 200, "message": "ok", "data": []}
    result = tool_gateway.execute_tool(
        Download(), {"file_ids": [], "destination_dir": str(target)},
        tool_gateway.RunContext(agent_id="google_cloud"),
    )
    assert result.status == "completed"
    assert result.undo_id == "undo1"
    assert snapshots == [[str(target.resolve())]]


def test_batch_delete_confirm_argument_still_requests_gateway_approval(monkeypatch):
    from backend.agent import tool_gateway
    from backend.agent.permissions import Decision
    from langchain_core.tools import StructuredTool

    monkeypatch.setenv("ARYA_TRUST_MODE", "auto_safe")
    assert tool_gateway.decide("delete_drive_files", {"confirm": True}, tool_gateway.classify(
        "delete_drive_files", {"confirm": True}
    ))[0] == Decision.ASK

    approval_requests = []
    deleted = []
    monkeypatch.setattr(workspace, "delete_restore_drive_file", lambda *args, **kwargs: deleted.append(args))
    monkeypatch.setattr(tool_gateway, "log_tool_audit", lambda **_kwargs: None)
    delete_tool = StructuredTool.from_function(
        func=workspace.delete_drive_files,
        name="delete_drive_files",
        description="Delete multiple Drive files",
    )
    result = tool_gateway.execute_tool(
        delete_tool, {"file_ids": ["f1"], "operation": "trash", "confirm": True},
        tool_gateway.RunContext(
            agent_id="google_cloud",
            approval_callback=lambda tool, args: approval_requests.append((tool.name, args)) or False,
        ),
    )
    assert result.status == "denied"
    assert approval_requests == [("delete_drive_files", {"file_ids": ["f1"], "operation": "trash", "confirm": True})]
    assert deleted == []


def test_unit_network_fixture_blocks_external_connections():
    import socket

    with pytest.raises(RuntimeError, match="External network access is disabled"):
        socket.create_connection(("203.0.113.10", 443), timeout=0.1)


def test_refresh_updates_dispatch_for_already_running_tool(monkeypatch):
    """Active StructuredTool instances dispatch to the refreshed module implementation."""
    import sys
    from types import SimpleNamespace
    from backend.tools import features

    module_name = "backend.tools._refresh_dispatch_fixture"
    def value():
        return "before"
    module = SimpleNamespace(value=value)
    monkeypatch.setitem(sys.modules, module_name, module)
    monkeypatch.setattr(features, "load_registry", lambda force=False: {"tools": {
        "refresh_dispatch_fixture": {
            "status": "valid", "enabled": True, "path": "unused",
            "module": module_name, "function": "value", "description": "fixture",
        }
    }})
    monkeypatch.setattr(features, "_load_module", lambda *_: module)

    tool = features.get_langchain_tools()[0]
    assert tool.invoke({})["data"] == "before"
    def value_after_refresh():
        return "after refresh"
    value_after_refresh.__name__ = "value"
    monkeypatch.setitem(sys.modules, module_name, SimpleNamespace(value=value_after_refresh))
    assert tool.invoke({})["data"] == "after refresh"

@pytest.mark.parametrize("destination", [
    "Desktop/profile icons",
    "~/Desktop/profile icons",
    r"\root\Desktop\profile icons",
    r"E:\root\Desktop\profile icons",
])
def test_drive_batch_resolves_real_desktop_and_creates_directory(tmp_path, monkeypatch, destination):
    from backend.agent.permissions import RiskClass, classify
    from backend.runtime import desktop

    root = tmp_path / "Redirected Desktop"
    root.mkdir()
    monkeypatch.setattr(desktop, "desktop_directory", lambda: root)
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(root))
    drive = Mock()
    drive.files.return_value.get.return_value.execute.return_value = {"size": "3"}
    monkeypatch.setattr(workspace, "_drive", lambda: drive)

    def download(file_id, destination_path, export_mime_type, max_bytes):
        from pathlib import Path
        folder = Path(destination_path)
        assert folder.is_dir()
        file = folder / "example.jpg"
        file.write_bytes(b"abc")
        return {"file_id": file_id, "path": str(file)}

    monkeypatch.setattr(workspace, "download_export_drive_file", download)
    expected = root / "profile icons"
    risk = classify("drive_download", {"destination_dir": destination})
    assert RiskClass.WRITE in risk.classes
    assert risk.paths == [str(expected)]
    legacy = classify("download_export_drive_file", {"destination_path": destination + "/example.jpg"})
    assert legacy.paths == [str(expected / "example.jpg")]
    result = workspace.drive_download(["example-id"], destination)
    assert result["status_code"] == 200
    assert (expected / "example.jpg").read_bytes() == b"abc"


def test_drive_desktop_alias_cannot_escape(tmp_path, monkeypatch):
    from backend.agent.permissions import classify
    from backend.runtime import desktop

    monkeypatch.setattr(desktop, "desktop_directory", lambda: tmp_path)
    assert classify("drive_download", {"destination_dir": "Desktop/../elsewhere"}).is_never
    with pytest.raises(ValueError, match="inside"):
        workspace.drive_download(["id"], "Desktop/../elsewhere")
