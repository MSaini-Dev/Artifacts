"""Regression tests for unattended Desktop routing with fixture Drive data."""

import json
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from backend.agent import desktop_workflow, orchestrator
from backend.runtime import desktop
from backend.tools import google_workspace

DOWNLOAD = (
    "Find the folder named `Fixture Source` in Google Drive, download it to my desktop, "
    "and rename the downloaded folder to `Fixture Result`. Preserve all its contents."
)
LOCAL_MOVE = (
    "The files have been downloaded already. Move the downloaded files from the Desktop root "
    "into the local folder named `Fixture Result`, without downloading them again."
)


def test_desktop_routes_use_current_intent():
    assert desktop_workflow.desktop_workflow_agent(DOWNLOAD) == "google_cloud"
    assert desktop_workflow.desktop_workflow_agent(LOCAL_MOVE) == "machine"
    assert desktop_workflow.desktop_workflow_agent("Download one file from Google Drive to Desktop") is None


def test_named_desktop_download_exposes_and_executes_typed_folder_search(monkeypatch):
    request = "Download the folder named MOHIT from Google Drive to my Windows Desktop."
    finder = StructuredTool.from_function(google_workspace.find_drive_folders)
    profile = {"system_prompt": "Google Cloud", "tool_names": [finder.name], "pinned_tools": [finder.name]}
    monkeypatch.setattr(orchestrator, "get_agent_profile", lambda _: profile)
    monkeypatch.setattr(orchestrator, "get_langchain_tools", lambda: [finder])
    monkeypatch.setattr(orchestrator, "filter_specialist_tools", lambda **_: ([], []))

    def search(*, query, page_size, page_token):
        assert query == "trashed = false and mimeType = 'application/vnd.google-apps.folder' and name = 'MOHIT'"
        return {"files": [{"id": "mohit-folder", "name": "MOHIT"}]}

    class SearchModel:
        def __init__(self, **_):
            pass

        def bind_tools(self, tools):
            assert finder in tools
            return self

        def invoke(self, messages):
            if messages[-1].type == "human":
                return AIMessage(content="", tool_calls=[{
                    "id": "folder-lookup", "name": finder.name,
                    "args": {"name": "MOHIT", "exact_match": True},
                }])
            assert json.loads(messages[-1].content)["data"] == [{"id": "mohit-folder", "name": "MOHIT"}]
            return AIMessage(content='{"status":"blocked","summary":"Fixture stops after search","artifacts":[]}')

    monkeypatch.setattr(google_workspace, "search_drive_files", search)
    monkeypatch.setattr(orchestrator, "BrainChatModel", SearchModel)

    tools, _ = orchestrator._get_specialist_tools("google_cloud", request)
    result = orchestrator._run_specialist("google_cloud", request, tools, max_turns=2, verbose=False)
    assert result["status"] == "blocked"
    assert result["summary"] == "Fixture stops after search"
    assert result["steps_used"] == 1


def test_named_folder_download_preserves_tree_and_verifies_files(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "desktop_directory", lambda: tmp_path)
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(tmp_path))

    def search(query, **_):
        if "name = 'Fixture Source'" in query:
            return {"files": [{"id": "root", "name": "Fixture Source"}]}
        if "'root' in parents" in query:
            return {"files": [
                {"id": "a", "name": "a.txt", "mimeType": "text/plain"},
                {"id": "child", "name": "nested", "mimeType": "application/vnd.google-apps.folder"},
            ]}
        assert "'child' in parents" in query
        return {"files": [{"id": "b", "name": "b.txt", "mimeType": "text/plain"}]}

    def download(file_id, destination_path, *_args, **_kwargs):
        Path(destination_path).write_text(file_id, encoding="utf-8")

    monkeypatch.setattr(google_workspace, "search_drive_files", search)
    monkeypatch.setattr(google_workspace, "download_export_drive_file", download)
    outcome = google_workspace.drive_download(
        folder_name="Fixture Source", destination_dir="Desktop/Fixture Result",
    )
    assert outcome["status_code"] == 200
    assert outcome["data"]["verified_files"] == 2
    assert (tmp_path / "Fixture Result" / "a.txt").read_text() == "a"
    assert (tmp_path / "Fixture Result" / "nested" / "b.txt").read_text() == "b"
    assert not (tmp_path / "a.txt").exists()
    assert not (tmp_path / "root").exists()


def test_desktop_batch_rejects_root_or_wrong_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "desktop_directory", lambda: tmp_path)
    for path in ("Desktop", "Desktop/wrong-name"):
        assert desktop_workflow.desktop_call_error(
            "google_cloud", "drive_download", {"folder_name": "Fixture Source", "destination_dir": path}, DOWNLOAD,
        )
    assert desktop_workflow.desktop_call_error(
        "google_cloud", "drive_download", {"folder_name": "Fixture Source", "destination_dir": "Desktop/Fixture Result"},
        DOWNLOAD,
    ) is None


def test_specialist_cannot_claim_desktop_success_without_tool_evidence(monkeypatch):
    class FabricatedSuccess:
        def __init__(self, **_):
            pass

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages):
            return AIMessage(content=json.dumps({"status": "done", "summary": "Files moved", "artifacts": []}))

    monkeypatch.setattr(orchestrator, "BrainChatModel", FabricatedSuccess)
    monkeypatch.setattr(orchestrator, "get_agent_profile", lambda _: {"system_prompt": "Fixture"})
    result = orchestrator._run_specialist(
        "machine", LOCAL_MOVE, [SimpleNamespace(name="machine_move_path")], verbose=False,
    )
    assert result["status"] == "failed"
    assert result["error"] == "desktop_result_unverified"

def test_orchestrator_routes_local_followup_without_cloud_tools(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(orchestrator, "refresh_tools_registry", lambda: None)
    monkeypatch.setattr(orchestrator, "list_agent_profiles", lambda: [
        {"id": "google_cloud", "name": "Google Cloud", "description": "Drive", "tool_names": ["drive_download"]},
        {"id": "machine", "name": "Machine", "description": "Host files", "tool_names": ["machine_move_path"]},
    ])
    monkeypatch.setattr(orchestrator, "score_agents", lambda _, profiles: [
        {**profile, "similarity": 1.0} for profile in profiles
    ])
    choose_tools = Mock(return_value=([SimpleNamespace(name="machine_move_path")], []))
    run = Mock(return_value={"status": "failed", "summary": "Fixture: not verified", "steps_used": 0})
    monkeypatch.setattr(orchestrator, "_get_specialist_tools", choose_tools)
    monkeypatch.setattr(orchestrator, "_run_specialist", run)
    answer = orchestrator._orchestrate(
        LOCAL_MOVE, agent_threshold=0.25, tool_top_k=10, max_turns=2,
        verbose=False, approval_callback=None,
    )
    assert choose_tools.call_args.args == ("machine", LOCAL_MOVE)
    assert run.call_args.kwargs["agent_id"] == "machine"
    assert "Fixture: not verified" in answer

def test_exact_my_drive_path_resolves_each_parent(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "desktop_directory", lambda: tmp_path)
    monkeypatch.setenv("ARYA_ALLOWED_ROOTS", str(tmp_path))
    requested = ["Personal", "Documents", "MOHIT"]
    queries = []
    fixture = {
        ("root", "Personal"): "personal-id",
        ("personal-id", "Documents"): "documents-id",
        ("documents-id", "MOHIT"): "correct-mohit-id",
    }

    def search(query, **_):
        queries.append(query)
        if "'correct-mohit-id' in parents" in query:
            return {"files": [{"id": "file", "name": "data.txt", "mimeType": "text/plain"}]}
        for (parent, name), folder_id in fixture.items():
            if f"'{parent}' in parents" in query and f"name = '{name}'" in query:
                return {"files": [{"id": folder_id, "name": name}]}
        raise AssertionError(f"Wrong lookup scope: {query}")

    monkeypatch.setattr(google_workspace, "search_drive_files", search)
    monkeypatch.setattr(google_workspace, "download_export_drive_file", lambda file_id, path, *_a, **_k: Path(path).write_text(file_id))
    result = google_workspace.drive_download(destination_dir="Desktop/MOHIT", folder_path=requested)
    assert result["status_code"] == 200
    assert (tmp_path / "MOHIT" / "data.txt").read_text() == "file"
    assert len(queries) == 4

    prompt = "In Google Drive, go to My Drive > Personal > Documents > MOHIT. Download the complete folder to my Desktop."
    assert desktop_workflow.desktop_call_error(
        "google_cloud", "drive_download", {"folder_name": "MOHIT", "destination_dir": "Desktop/MOHIT"}, prompt,
    )
    assert desktop_workflow.desktop_call_error(
        "google_cloud", "drive_download", {"folder_path": requested, "destination_dir": "Desktop/MOHIT"}, prompt,
    ) is None
