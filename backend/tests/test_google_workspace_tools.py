import base64
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
import pytest

from backend.agent import agent_profiles
from backend.agent.routers import route_tools
from backend.tools import features
from backend.tools import drive_search
from backend.tools import google_workspace


def _google_credentials(*, expired, refresh_token="saved-refresh-token"):
    expiry = datetime.now(timezone.utc) + timedelta(hours=1)
    if expired:
        expiry -= timedelta(hours=2)
    return Credentials(
        token="cached-access-token",
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id="test-client-id",
        client_secret="test-client-secret",
        scopes=google_workspace._SCOPES,
        expiry=expiry,
    )


def test_expired_google_token_refreshes_and_persists_rotated_refresh_token(tmp_path, monkeypatch):
    token_path = tmp_path / "google-token.json"
    token_path.write_text(_google_credentials(expired=True).to_json(), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_PATH", str(token_path))

    def refresh(credentials, request):
        assert request is not None
        credentials.token = "new-access-token"
        credentials._refresh_token = "rotated-refresh-token"
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)

    monkeypatch.setattr(Credentials, "refresh", refresh)

    credentials = google_workspace._credentials()
    saved = json.loads(token_path.read_text(encoding="utf-8"))

    assert credentials.token == "new-access-token"
    assert saved["token"] == "new-access-token"
    assert saved["refresh_token"] == "rotated-refresh-token"
    assert not google_workspace._reauthorization_marker(token_path).exists()


def test_refresh_google_workspace_token_forces_refresh_and_persists_credentials(tmp_path, monkeypatch):
    token_path = tmp_path / "google-token.json"
    token_path.write_text(_google_credentials(expired=False).to_json(), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_PATH", str(token_path))

    def refresh(credentials, request):
        assert request is not None
        credentials.token = "refreshed-access-token"
        credentials.expiry = datetime.now(timezone.utc) + timedelta(hours=1)

    monkeypatch.setattr(Credentials, "refresh", refresh)

    result = google_workspace.refresh_google_workspace_token()
    saved = json.loads(token_path.read_text(encoding="utf-8"))

    assert result == "Google Workspace access token refreshed successfully."
    assert saved["token"] == "refreshed-access-token"


def test_forced_google_token_refresh_without_refresh_token_preserves_credentials(tmp_path, monkeypatch):
    token_path = tmp_path / "google-token.json"
    credential_data = json.loads(_google_credentials(expired=False, refresh_token=None).to_json())
    credential_data["refresh_token"] = None
    original = json.dumps(credential_data)
    token_path.write_text(original, encoding="utf-8")
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_PATH", str(token_path))

    with pytest.raises(google_workspace.GoogleReauthorizationRequired, match="reusable refresh token"):
        google_workspace.refresh_google_workspace_token()

    assert token_path.read_text(encoding="utf-8") == original
    assert not google_workspace._reauthorization_marker(token_path).exists()


def test_invalid_google_refresh_requires_reconnect_without_browser_retry(tmp_path, monkeypatch):
    token_path = tmp_path / "google-token.json"
    token_path.write_text(_google_credentials(expired=True).to_json(), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_PATH", str(token_path))
    refresh = Mock(side_effect=RefreshError("invalid_grant: Bad Request"))
    monkeypatch.setattr(Credentials, "refresh", refresh)
    flow = Mock(side_effect=AssertionError("tool calls must not open a browser"))
    monkeypatch.setattr(google_workspace, "_start_authorization_flow", flow)

    with pytest.raises(google_workspace.GoogleReauthorizationRequired, match="invalid, revoked, or expired"):
        google_workspace._credentials()

    marker_path = google_workspace._reauthorization_marker(token_path)
    assert not token_path.exists()
    assert marker_path.exists()

    # A later tool call returns the reconnect requirement instead of trying the
    # same token again or silently launching a browser.
    with pytest.raises(google_workspace.GoogleReauthorizationRequired, match="Reconnect Google Workspace"):
        google_workspace._credentials()
    refresh.assert_called_once()
    flow.assert_not_called()


def test_valid_cached_google_token_runs_tool_without_refresh(tmp_path, monkeypatch):
    token_path = tmp_path / "google-token.json"
    token_path.write_text(_google_credentials(expired=False).to_json(), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_PATH", str(token_path))
    refresh = Mock(side_effect=AssertionError("valid cached credentials should not refresh"))
    monkeypatch.setattr(Credentials, "refresh", refresh)

    task_service = Mock()
    task_service.tasklists.return_value.list.return_value.execute.return_value = {
        "items": [{"id": "list-1", "title": "Work"}],
    }
    monkeypatch.setattr("googleapiclient.discovery.build", Mock(return_value=task_service))

    result = google_workspace.manage_tasklists(operation="list")

    assert result["items"][0]["id"] == "list-1"
    refresh.assert_not_called()


def test_initial_google_authorization_requests_offline_access(tmp_path, monkeypatch):
    from google_auth_oauthlib.flow import InstalledAppFlow

    client_secret = tmp_path / "client-secret.json"
    client_secret.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(google_workspace, "_client_secret_path", lambda: client_secret)
    flow = Mock()
    flow.run_local_server.return_value = _google_credentials(expired=False)
    factory = Mock(return_value=flow)
    monkeypatch.setattr(InstalledAppFlow, "from_client_secrets_file", factory)

    google_workspace._start_authorization_flow()

    factory.assert_called_once_with(str(client_secret), google_workspace._SCOPES)
    flow.run_local_server.assert_called_once_with(port=0, access_type="offline", prompt="consent")


def test_missing_workspace_token_requires_explicit_consent_command(tmp_path, monkeypatch):
    token_path = tmp_path / "google-token.json"
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_PATH", str(token_path))
    start_flow = Mock(side_effect=AssertionError("tool execution must not open a browser"))
    monkeypatch.setattr(google_workspace, "_start_authorization_flow", start_flow)

    with pytest.raises(
        google_workspace.GoogleReauthorizationRequired,
        match="python -m backend.tools._google_workspace_auth",
    ):
        google_workspace._credentials()

    start_flow.assert_not_called()
    assert not token_path.exists()


def test_explicit_reauthorization_saves_refresh_token_and_clears_marker(tmp_path, monkeypatch):
    token_path = tmp_path / "google-token.json"
    marker_path = google_workspace._reauthorization_marker(token_path)
    marker_path.write_text("Reconnect required.\n", encoding="utf-8")
    credentials = _google_credentials(expired=False)
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_PATH", str(token_path))
    monkeypatch.setattr(google_workspace, "_start_authorization_flow", lambda: credentials)

    assert google_workspace._reauthorize_google_workspace() == "Google Workspace reconnected successfully."

    saved = json.loads(token_path.read_text(encoding="utf-8"))
    assert saved["refresh_token"] == "saved-refresh-token"
    assert not marker_path.exists()


def test_other_google_refresh_error_keeps_token_and_returns_retryable_error(tmp_path, monkeypatch):
    token_path = tmp_path / "google-token.json"
    token_path.write_text(_google_credentials(expired=True).to_json(), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_WORKSPACE_TOKEN_PATH", str(token_path))
    monkeypatch.setattr(Credentials, "refresh", Mock(side_effect=RefreshError("temporarily unavailable")))

    with pytest.raises(google_workspace.GoogleAuthenticationError, match="retry later"):
        google_workspace._credentials()

    assert token_path.exists()
    assert not google_workspace._reauthorization_marker(token_path).exists()


def test_search_drive_files_passes_search_and_pagination(monkeypatch):
    drive = Mock()
    request = drive.files.return_value.list.return_value
    request.execute.return_value = {"files": [{"id": "file-1"}]}
    monkeypatch.setattr(google_workspace, "_drive", lambda: drive)

    result = google_workspace.search_drive_files(
        query="name contains 'report'",
        page_size=5,
        page_token="next",
    )

    assert result == {"files": [{"id": "file-1"}]}
    drive.files.return_value.list.assert_called_once()
    params = drive.files.return_value.list.call_args.kwargs
    assert params["q"] == "name contains 'report'"
    assert params["pageSize"] == 5
    assert params["pageToken"] == "next"


def test_legacy_drive_folder_search_uses_shared_oauth_and_paginates(monkeypatch):
    from backend.tools import features
    import sys
    features.refresh_tools_registry()
    requests = []

    def search_drive_files(*, query, page_size, page_token):
        requests.append((query, page_size, page_token))
        if not page_token:
            return {
                "files": [{"id": "folder-1", "name": "Agent profile"}],
                "nextPageToken": "next",
            }
        return {"files": [{"id": "folder-2", "name": "Owner's folder"}]}

    workspace = sys.modules["backend.tools.google_workspace"]
    monkeypatch.setattr(workspace, "search_drive_files", search_drive_files)

    result = drive_search.list_drive_folders_by_name(["Agent profile", "Owner's folder"])

    expected_query = (
        "mimeType = 'application/vnd.google-apps.folder' and trashed = false "
        "and (name = 'Agent profile' or name = 'Owner\\'s folder')"
    )
    assert result == [
        {"id": "folder-1", "name": "Agent profile"},
        {"id": "folder-2", "name": "Owner's folder"},
    ]
    assert requests == [(expected_query, 1000, ""), (expected_query, 1000, "next")]


def test_legacy_drive_folder_listing_uses_shared_oauth(monkeypatch):
    from backend.tools import features
    import sys
    features.refresh_tools_registry()
    requests = []

    def search_drive_files(*, query, page_size, page_token):
        requests.append((query, page_size, page_token))
        return {
            "files": [{"id": "file-1", "name": "report.pdf", "mimeType": "application/pdf"}],
        }

    workspace = sys.modules["backend.tools.google_workspace"]
    monkeypatch.setattr(workspace, "search_drive_files", search_drive_files)

    result = drive_search.list_drive_folder_items("folder'one")

    assert requests == [("'folder\\'one' in parents and trashed = false", 1000, "")]
    assert result == [{"id": "file-1", "name": "report.pdf", "mimeType": "application/pdf"}]


def test_find_drive_folders_builds_typed_query_and_reads_every_page(monkeypatch):
    requests = []

    def search_drive_files(*, query, page_size, page_token):
        requests.append((query, page_size, page_token))
        if not page_token:
            return {
                "files": [{"id": "folder-1", "name": "MOHIT"}],
                "nextPageToken": "next",
            }
        return {"files": [{"id": "folder-2", "name": "MOHIT archive"}]}

    monkeypatch.setattr(google_workspace, "search_drive_files", search_drive_files)

    result = google_workspace.find_drive_folders(
        name="MOHIT",
        parent_id="parent'one",
        exact_match=True,
        page_size=50,
    )

    expected_query = (
        "trashed = false and mimeType = 'application/vnd.google-apps.folder' "
        "and 'parent\\'one' in parents and name = 'MOHIT'"
    )
    assert result["status_code"] == 200
    assert result["data"] == [
        {"id": "folder-1", "name": "MOHIT"},
        {"id": "folder-2", "name": "MOHIT archive"},
    ]
    assert requests == [(expected_query, 50, ""), (expected_query, 50, "next")]


@pytest.mark.parametrize(("parent_id", "expected_paths"), [
    ("", [["MOHIT"], ["PERSONAL", "DOCUMENT", "MOHIT"]]),
    ("personal-id", [["DOCUMENT", "MOHIT"]]),
])
def test_recursive_drive_folder_search_follows_parent_ids_across_pages(monkeypatch, parent_id, expected_paths):
    folder_mime = "application/vnd.google-apps.folder"

    def folder(folder_id, name, parent):
        return {"id": folder_id, "name": name, "mimeType": folder_mime, "parents": [parent]}

    files = Mock()
    files.get.return_value.execute.return_value = {"id": parent_id or "root-id", "mimeType": folder_mime}
    files.list.return_value.execute.side_effect = [
        {"nextPageToken": "page-2", "files": [
            folder("nested-match", "MOHIT", "document-id"),
            folder("outside-match", "MOHIT", "shared-folder-id"),
        ]},
        {"files": [
            folder("personal-id", "PERSONAL", "root-id"),
            folder("document-id", "DOCUMENT", "personal-id"),
            folder("root-match", "MOHIT", "root-id"),
            folder("different-name", "Mohit archive", "document-id"),
        ]},
    ]
    drive = Mock()
    drive.files.return_value = files
    monkeypatch.setattr(google_workspace, "_drive", lambda: drive)

    result = google_workspace.find_drive_folders(
        name="Mohit", parent_id=parent_id, exact_match=True, page_size=5, recursive=True,
    )

    assert result["status_code"] == 200
    assert [item["relative_path"] for item in result["data"]] == expected_paths
    files.get.assert_called_once_with(fileId=parent_id or "root", fields="id,mimeType")
    first, second = [call.kwargs for call in files.list.call_args_list]
    assert first["q"] == f"trashed = false and mimeType = '{folder_mime}'"
    assert first["pageSize"] == 5
    assert second == {**first, "pageToken": "page-2"}


def test_add_task_includes_optional_fields(monkeypatch):
    tasks = Mock()
    tasks.tasks.return_value.insert.return_value.execute.return_value = {"id": "task-1"}
    monkeypatch.setattr(google_workspace, "_tasks", lambda: tasks)

    result = google_workspace.add_task(
        tasklist_id="list-1",
        title="Prepare report",
        notes="Include latest figures",
        due="2026-11-30T00:00:00.000Z",
        parent_task_id="parent-1",
        previous_task_id="previous-1",
    )

    assert result == {"id": "task-1"}
    tasks.tasks.return_value.insert.assert_called_once_with(
        tasklist="list-1",
        body={
            "title": "Prepare report",
            "notes": "Include latest figures",
            "due": "2026-11-30T00:00:00.000Z",
        },
        parent="parent-1",
        previous="previous-1",
    )


def test_send_email_uses_gmail_send_api(monkeypatch):
    gmail = Mock()
    gmail.users.return_value.messages.return_value.send.return_value.execute.return_value = {
        "id": "message-1"
    }
    monkeypatch.setattr(google_workspace, "_gmail", lambda: gmail)
    monkeypatch.setattr(google_workspace, "_email_message", lambda *args: "encoded-message")

    result = google_workspace.send_email(
        to="person@example.com",
        subject="Hello",
        body="Message body",
    )

    assert result == {"id": "message-1"}
    gmail.users.return_value.messages.return_value.send.assert_called_once_with(
        userId="me",
        body={"raw": "encoded-message"},
    )


def test_read_email_adds_decoded_plain_text(monkeypatch):
    gmail = Mock()
    gmail.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        "id": "message-1",
        "payload": {
            "mimeType": "multipart/alternative",
            "parts": [
                {
                    "mimeType": "text/plain",
                    "body": {"data": base64.urlsafe_b64encode(b"Hello there").decode("ascii").rstrip("=")},
                }
            ],
        },
    }
    monkeypatch.setattr(google_workspace, "_gmail", lambda: gmail)

    result = google_workspace.read_email(message_id="message-1")

    assert result["body_text"] == "Hello there"


def test_create_tasklist_calls_tasks_api(monkeypatch):
    tasks = Mock()
    tasks.tasklists.return_value.insert.return_value.execute.return_value = {"id": "list-1"}
    monkeypatch.setattr(google_workspace, "_tasks", lambda: tasks)

    assert google_workspace.create_tasklist("Work") == {"id": "list-1"}
    tasks.tasklists.return_value.insert.assert_called_once_with(body={"title": "Work"})


def test_permanent_drive_delete_requires_explicit_confirmation(monkeypatch):
    drive = Mock()
    monkeypatch.setattr(google_workspace, "_drive", lambda: drive)

    try:
        google_workspace.delete_restore_drive_file(
            file_id="file-1",
            operation="permanent_delete",
        )
    except ValueError as error:
        assert "confirm_permanent=true" in str(error)
    else:
        raise AssertionError("Permanent deletion should require explicit confirmation")

    drive.files.return_value.delete.assert_not_called()


def test_registry_exposes_38_google_workspace_tools_and_removes_legacy_names():
    tools = features._discover_tools()
    workspace_path = str(google_workspace.__file__)
    google_tools = {
        name for name, info in tools.items()
        if info.get("path") == workspace_path
    }

    assert len(google_tools) == 38
    assert {
        "send_email",
        "read_email",
        "create_tasklist",
        "add_task",
        "refresh_google_workspace_token",
        "drive_find",
        "find_drive_folders",
        "drive_download",
        "tasks_manage",
        "delete_drive_files",
        "delete_tasks",
    } <= google_tools
    assert not {
        "google_task_manager",
        "mark_tasks_completed",
        "get_editable_sheets",
        "get_editable_google_sheets",
        "list_editable_sheets",
        "upload_file_to_drive",
        "get_drive_service",
    } & tools.keys()


def test_multistep_drive_request_routes_every_required_real_tool():
    discovered = features._discover_tools()
    workspace_path = str(google_workspace.__file__)
    descriptions = {
        name: info["description"]
        for name, info in discovered.items()
        if info.get("path") == workspace_path
    }
    real_names = [
        "search_drive_files",
        "list_drive_folder_items",
        "download_export_drive_file",
    ]
    descriptions.update({
        name: descriptions.get(name)
        or {
            "search_drive_files": "Search and list Google Drive files and folders.",
            "list_drive_folder_items": "List non-trashed items inside a Drive folder.",
            "download_export_drive_file": "Download or export a Drive file.",
        }[name]
        for name in real_names
    })

    find_tools = set(route_tools(
        "Find the Google Drive folder named Agent_Profile",
        real_names,
        descriptions,
        top_k=15,
        score_threshold=-1.0,
        minimum=3,
    ))
    list_tools = set(route_tools(
        "List the contents of the found Agent_Profile folder",
        real_names,
        descriptions,
        top_k=15,
        score_threshold=-1.0,
        minimum=3,
    ))
    download_tools = set(route_tools(
        "Download the first file found in the folder",
        real_names,
        descriptions,
        top_k=15,
        score_threshold=-1.0,
        minimum=3,
    ))

    needed_across_steps = set().union(find_tools, list_tools, download_tools)
    assert "search_drive_files" in find_tools
    assert "list_drive_folder_items" in list_tools
    assert "download_export_drive_file" in download_tools
    assert needed_across_steps == set(real_names)


def test_tasklist_request_routes_to_refresh_and_tasklist_tools():
    discovered = features._discover_tools()
    workspace_path = str(google_workspace.__file__)
    google_tools = {
        name: info["description"]
        for name, info in discovered.items()
        if info.get("path") == workspace_path
    }

    routed = route_tools(
        "Refresh Google Workspace authentication, then list and count every Google Tasks task list and return its names and IDs.",
        list(google_tools),
        google_tools,
        top_k=15,
    )

    assert {"refresh_google_workspace_token", "manage_tasklists"} <= set(routed)


def test_existing_builtin_profiles_migrate_unavailable_tool_names(tmp_path, monkeypatch):
    database_path = tmp_path / "profiles.db"

    def connect():
        connection = sqlite3.connect(database_path)
        connection.row_factory = sqlite3.Row
        return connection

    monkeypatch.setattr(agent_profiles, "get_db_connection", connect)
    monkeypatch.setattr(
        agent_profiles,
        "load_registry",
        lambda force=False: {"tools": features._discover_tools()},
    )
    with connect() as connection:
        connection.execute(
            """
            CREATE TABLE Agent_Profile (
                ID TEXT PRIMARY KEY,
                Name TEXT NOT NULL,
                Description TEXT NOT NULL,
                System_Prompt TEXT NOT NULL,
                Tool_Names TEXT NOT NULL,
                Profile_Photo TEXT,
                Is_Built_In INTEGER NOT NULL DEFAULT 0,
                Created_At TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                Updated_At TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        connection.execute(
            """
            INSERT INTO Agent_Profile (ID, Name, Description, System_Prompt, Tool_Names, Is_Built_In)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (
                "google_cloud",
                "Google Cloud",
                "",
                "",
                json.dumps(["send_email", "removed_tool", "get_drive_service"]),
            ),
        )
        connection.execute(
            """
            INSERT INTO Agent_Profile (ID, Name, Description, System_Prompt, Tool_Names, Is_Built_In)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (
                "assistant",
                "Assistant",
                "",
                "",
                json.dumps(["send_email", "google_task_manager", "get_drive_service"]),
            ),
        )

    agent_profiles.ensure_agent_profile_schema()

    with connect() as connection:
        row = connection.execute(
            "SELECT Tool_Names FROM Agent_Profile WHERE ID = ?",
            ("google_cloud",),
        ).fetchone()
    google_cloud_names = json.loads(row["Tool_Names"])
    assert "refresh_google_workspace_token" in google_cloud_names
    assert "list_drive_root_items" in google_cloud_names
    assert {"send_email", "read_email", "create_tasklist", "add_task"} <= set(google_cloud_names)
    assert not {"removed_tool", "get_drive_service"} & set(google_cloud_names)

    with connect() as connection:
        connection.execute(
            """
            UPDATE Agent_Profile
            SET Tool_Names = ?, Pinned_Tools = ?, Prompt_Version = 3
            WHERE ID = ?
            """,
            (
                json.dumps(["send_email"]),
                json.dumps(["search_drive_files", "download_export_drive_file", "list_tasks"]),
                "google_cloud",
            ),
        )
    agent_profiles.ensure_agent_profile_schema()

    with connect() as connection:
        row = connection.execute(
            "SELECT Tool_Names, Pinned_Tools, System_Prompt, Prompt_Version FROM Agent_Profile WHERE ID = ?",
            ("google_cloud",),
        ).fetchone()
    google_cloud_names = json.loads(row["Tool_Names"])
    google_pinned_names = json.loads(row["Pinned_Tools"])
    assert "refresh_google_workspace_token" in google_cloud_names
    assert {"manage_tasklists", "refresh_google_workspace_token"} <= set(google_pinned_names)
    assert "refresh_google_workspace_token once" in row["System_Prompt"]
    assert row["Prompt_Version"] == 6

    # A registry refresh can add batch tools after a profile has already reached
    # the current prompt version. Existing defaults still need the capabilities.
    with connect() as connection:
        connection.execute(
            "UPDATE Agent_Profile SET Tool_Names=?, Pinned_Tools=? WHERE ID='google_cloud'",
            (json.dumps(["search_drive_files"]), json.dumps(["search_drive_files"])),
        )
    refreshed = agent_profiles.get_agent_profile("google_cloud")
    enabled_batch = {"drive_find", "drive_download"}
    assert enabled_batch <= set(refreshed["tool_names"])
    assert enabled_batch <= set(refreshed["pinned_tools"])

    with connect() as connection:
        row = connection.execute(
            "SELECT Tool_Names FROM Agent_Profile WHERE ID = ?",
            ("assistant",),
        ).fetchone()
    assistant_names = json.loads(row["Tool_Names"])
    assert assistant_names == []
