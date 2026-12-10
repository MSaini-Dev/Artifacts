"""Compatibility Drive tools backed by the shared Google Workspace OAuth client."""

from typing import Dict, List


def _escape_query_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def list_drive_folders_by_name(names: List[str]) -> List[Dict[str, str]]:
    """Search Drive for folders whose names match any supplied name."""
    from backend.tools.google_workspace import search_drive_files

    name_conditions = [
        f"name = '{_escape_query_value(name)}'"
        for name in names
        if name
    ]
    if not name_conditions:
        return []

    query = (
        "mimeType = 'application/vnd.google-apps.folder' "
        f"and trashed = false and ({' or '.join(name_conditions)})"
    )
    results: List[Dict[str, str]] = []
    page_token = ""
    while True:
        response = search_drive_files(
            query=query,
            page_size=1000,
            page_token=page_token,
        )
        results.extend(
            {
                "id": str(file.get("id") or ""),
                "name": str(file.get("name") or ""),
            }
            for file in response.get("files", [])
        )
        page_token = response.get("nextPageToken", "")
        if not page_token:
            return results


def list_drive_folder_items(folder_id: str) -> List[Dict[str, str]]:
    """List non-trashed items inside a Drive folder."""
    from backend.tools.google_workspace import search_drive_files

    query = f"'{_escape_query_value(folder_id)}' in parents and trashed = false"
    items: List[Dict[str, str]] = []
    page_token = ""
    while True:
        response = search_drive_files(
            query=query,
            page_size=1000,
            page_token=page_token,
        )
        items.extend(
            {
                "id": str(file.get("id") or ""),
                "name": str(file.get("name") or ""),
                "mimeType": str(file.get("mimeType") or ""),
            }
            for file in response.get("files", [])
        )
        page_token = response.get("nextPageToken", "")
        if not page_token:
            return items
