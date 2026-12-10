"""Playlist management backed by per-playlist CSV files in playlists/."""

import csv
import re
from pathlib import Path
from typing import Dict, List

from backend.music.library import get_playlists_dir, get_song_by_id, search_songs

PLAYLIST_COLUMNS = ["song_id", "position"]


def _playlist_path(name: str) -> Path:
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip()).strip("_").lower()
    if not safe_name:
        raise ValueError("Playlist name cannot be empty.")
    return get_playlists_dir() / f"{safe_name}.csv"


def _read_playlist_rows(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"Playlist '{path.stem}' does not exist.")
    with path.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_playlist_rows(path: Path, rows: List[Dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=PLAYLIST_COLUMNS)
        writer.writeheader()
        for idx, row in enumerate(rows, start=1):
            writer.writerow({"song_id": row["song_id"], "position": str(idx)})


def create_playlist(name: str) -> str:
    """Create a new empty playlist CSV."""
    path = _playlist_path(name)
    if path.exists():
        return f"Playlist '{path.stem}' already exists."
    _write_playlist_rows(path, [])
    return f"Created playlist '{path.stem}' at {path.name}."


def add_to_playlist(playlist_name: str, song_id_or_query: str) -> Dict[str, str]:
    """Add a song to a playlist by exact song_id or by searching title/artist."""
    path = _playlist_path(playlist_name)
    if not path.exists():
        _write_playlist_rows(path, [])

    song = get_song_by_id(song_id_or_query)
    if song is None:
        matches = search_songs(song_id_or_query)
        if not matches:
            raise ValueError(f"No song found matching '{song_id_or_query}'.")
        song = matches[0]

    rows = _read_playlist_rows(path)
    if any(r["song_id"] == song["id"] for r in rows):
        return {"status": "already_in_playlist", "playlist": path.stem, "song_id": song["id"], "title": song["title"]}

    rows.append({"song_id": song["id"], "position": str(len(rows) + 1)})
    _write_playlist_rows(path, rows)
    return {"status": "added", "playlist": path.stem, "song_id": song["id"], "title": song["title"]}


def remove_from_playlist(playlist_name: str, song_id: str) -> str:
    """Remove a song from a playlist by song_id."""
    path = _playlist_path(playlist_name)
    rows = _read_playlist_rows(path)
    new_rows = [r for r in rows if r["song_id"] != song_id.strip()]
    if len(new_rows) == len(rows):
        return f"Song '{song_id}' was not in playlist '{path.stem}'."
    _write_playlist_rows(path, new_rows)
    return f"Removed song '{song_id}' from playlist '{path.stem}'."


def list_playlists() -> List[Dict[str, object]]:
    """List all playlists and their song counts."""
    playlists_dir = get_playlists_dir()
    result = []
    for p in sorted(playlists_dir.glob("*.csv")):
        rows = _read_playlist_rows(p)
        result.append({"name": p.stem, "song_count": len(rows), "file": p.name})
    return result


def show_playlist(playlist_name: str) -> List[Dict[str, str]]:
    """Return full song details for all songs in a playlist."""
    path = _playlist_path(playlist_name)
    rows = _read_playlist_rows(path)
    songs = []
    for row in rows:
        song = get_song_by_id(row["song_id"])
        if song:
            songs.append({"position": row.get("position", ""), **song})
        else:
            songs.append({"position": row.get("position", ""), "id": row["song_id"], "title": "(missing from library.csv)"})
    return songs


def rename_playlist(old_name: str, new_name: str) -> str:
    """Rename a playlist CSV."""
    old_path = _playlist_path(old_name)
    if not old_path.exists():
        raise FileNotFoundError(f"Playlist '{old_path.stem}' does not exist.")
    new_path = _playlist_path(new_name)
    if new_path.exists():
        raise FileExistsError(f"Playlist '{new_path.stem}' already exists.")
    old_path.rename(new_path)
    return f"Renamed playlist '{old_path.stem}' to '{new_path.stem}'."


def delete_playlist(playlist_name: str) -> str:
    """Delete a playlist CSV."""
    path = _playlist_path(playlist_name)
    if not path.exists():
        raise FileNotFoundError(f"Playlist '{path.stem}' does not exist.")
    path.unlink()
    return f"Deleted playlist '{path.stem}'."
