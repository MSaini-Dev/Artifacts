import pytest

from backend.agent import routers
from backend.agent.embeddings import HashEmbedder
from backend.scripts.suggest_tool_threshold import suggest_threshold


def test_suggest_threshold_optimizes_labeled_micro_f1():
    examples = [
        ([("relevant", 0.8), ("other", 0.3)], {"relevant"}),
        ([("other", 0.9), ("relevant", 0.4)], {"relevant"}),
    ]

    result = suggest_threshold(
        examples,
        minimum=1,
        maximum=2,
        default_threshold=0.2,
    )

    assert result["threshold"] == 0.4
    assert result["f1"] == pytest.approx(0.8)


def test_suggest_threshold_requires_labels_for_candidate_tools():
    with pytest.raises(ValueError, match="at least one candidate tool"):
        suggest_threshold([([("candidate", 0.5)], {"missing"})])


def test_production_defaults_do_not_boost_unrequested_list_tools(monkeypatch):
    monkeypatch.setattr(routers, "embed_batch", HashEmbedder().embed_batch)
    request = "Download the quarterly report from my Google Drive folder"
    descriptions = {
        "search_drive_files": "Search Google Drive files by name or query",
        "download_export_drive_file": "Download or export a Google Drive file",
        "manage_tasklists": "List and manage Google Tasks task lists",
        "send_email": "Send an email using Gmail",
        "delete_drive_file": "Delete a file from Google Drive",
        "browser_search": "Search the web in a browser",
        "list_tasks": "List Google Tasks",
    }

    selected = routers.route_tools(request, list(descriptions), descriptions)

    assert selected == ["search_drive_files", "download_export_drive_file"]


@pytest.mark.parametrize(
    ("user_request", "safe_name", "destructive_name", "safe_description", "destructive_description"),
    [
        (
            "Download the quarterly report",
            "download_report",
            "delete_report",
            "Download or export a report",
            "Delete a report",
        ),
        (
            "List the project files",
            "list_project_files",
            "remove_project_files",
            "List project files",
            "Remove project files",
        ),
        (
            "Search the web for this topic",
            "search_web",
            "send_email",
            "Search the web",
            "Send an email",
        ),
        (
            "Get the process status",
            "get_process_status",
            "stop_process",
            "Get process status",
            "Stop a process",
        ),
    ],
)
def test_destructive_tools_are_not_added_for_non_destructive_requests(
    monkeypatch,
    user_request,
    safe_name,
    destructive_name,
    safe_description,
    destructive_description,
):
    monkeypatch.setattr(routers, "embed_batch", HashEmbedder().embed_batch)
    names = [safe_name, destructive_name]
    descriptions = {
        safe_name: safe_description,
        destructive_name: destructive_description,
    }

    selected = routers.route_tools(
        user_request,
        names,
        descriptions,
        score_threshold=-1.0,
        minimum=2,
        maximum=2,
    )

    assert safe_name in selected
    assert destructive_name not in selected


@pytest.mark.parametrize(
    ("user_request", "tool_name", "description"),
    [
        ("Delete this temporary file", "delete_file", "Delete a file"),
        ("Trash this temporary file", "delete_file", "Delete a file"),
        ("Erase this temporary file", "delete_file", "Delete a file"),
        ("Purge this old task", "remove_task", "Remove a task"),
        ("Discard this draft", "delete_draft", "Delete a draft"),
        ("Get rid of this backup", "delete_backup", "Delete a backup"),
        ("Wipe out this cache", "clear_cache", "Clear or wipe a cache"),
        ("Remove this old task", "remove_task", "Remove a task"),
        ("Stop the running process", "stop_process", "Stop a process"),
        ("Send the weekly report", "send_email", "Send an email"),
        ("Format the backup disk", "format_disk", "Format a disk"),
    ],
)
def test_matching_destructive_intent_keeps_intent_tool(
    monkeypatch,
    user_request,
    tool_name,
    description,
):
    monkeypatch.setattr(routers, "embed_batch", HashEmbedder().embed_batch)

    selected = routers.route_tools(
        user_request,
        [tool_name],
        {tool_name: description},
        score_threshold=-1.0,
        minimum=1,
        maximum=1,
    )

    assert selected == [tool_name]


@pytest.mark.parametrize(
    ("user_request", "expected_tool", "other_tool", "descriptions"),
    [
        (
            "Download the quarterly report",
            "download_report",
            "delete_report",
            {"download_report": "Download or export a report", "delete_report": "Delete a report"},
        ),
        (
            "Read the project summary",
            "read_summary",
            "write_summary",
            {"read_summary": "Read a project summary", "write_summary": "Write or overwrite a project summary"},
        ),
        (
            "List the project files",
            "list_project_files",
            "remove_project_files",
            {"list_project_files": "List project files", "remove_project_files": "Remove project files"},
        ),
        (
            "Search the web for this topic",
            "search_web",
            "send_email",
            {"search_web": "Search the web", "send_email": "Send an email"},
        ),
        (
            "Get the process status",
            "get_process_status",
            "stop_process",
            {"get_process_status": "Get process status", "stop_process": "Stop a process"},
        ),
    ],
)
def test_similar_action_pair_ranking(
    monkeypatch,
    user_request,
    expected_tool,
    other_tool,
    descriptions,
):
    monkeypatch.setattr(routers, "embed_batch", HashEmbedder().embed_batch)

    selected = routers.route_tools(
        user_request,
        [expected_tool, other_tool],
        descriptions,
        score_threshold=-1.0,
        minimum=1,
        maximum=2,
    )

    assert selected[0] == expected_tool
