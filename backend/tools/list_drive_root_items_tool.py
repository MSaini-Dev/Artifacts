"""List all items in the Google Drive root using the shared OAuth client."""

from typing import Dict, List


def list_drive_root_items() -> List[Dict[str, str]]:
    """Return root item names, IDs, and MIME types across all result pages."""
    from backend.tools.google_workspace import search_drive_files

    files: List[Dict[str, str]] = []
    page_token = ""
    while True:
        response = search_drive_files(
            query="'root' in parents and trashed = false",
            page_size=1000,
            page_token=page_token,
        )
        files.extend(response.get("files", []))
        page_token = response.get("nextPageToken", "")
        if not page_token:
            break

    return [
        {
            "name": item.get("name"),
            "id": item.get("id"),
            "mimeType": item.get("mimeType"),
        }
        for item in files
    ]
