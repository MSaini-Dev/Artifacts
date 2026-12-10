"""Local music library management backed by library.csv."""

import csv
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

LIBRARY_COLUMNS = [
    "id",
    "title",
    "artist",
    "language",
    "tags",
    "filename",
    "youtube_url",
    "duration",
    "added_date",
]

_LOCK = threading.Lock()


def get_music_root() -> Path:
    """Return the root directory for the music library (songs/, playlists/, library.csv)."""
    env_dir = os.getenv("ARYA_MUSIC_DIR")
    if env_dir:
        root = Path(env_dir).expanduser().resolve()
    else:
        root = Path(__file__).resolve().parents[2] / "music"
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_songs_dir() -> Path:
    d = get_music_root() / "songs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_playlists_dir() -> Path:
    d = get_music_root() / "playlists"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_library_csv() -> Path:
    csv_path = get_music_root() / "library.csv"
    if not csv_path.exists():
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=LIBRARY_COLUMNS)
            writer.writeheader()
    return csv_path


def read_library() -> List[Dict[str, str]]:
    """Read all songs from library.csv."""
    with _LOCK:
        csv_path = get_library_csv()
        with csv_path.open("r", newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))


def write_library(rows: List[Dict[str, Any]]) -> None:
    """Write all songs to library.csv."""
    with _LOCK:
        csv_path = get_library_csv()
        with csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=LIBRARY_COLUMNS)
            writer.writeheader()
            for row in rows:
                writer.writerow({col: str(row.get(col, "") or "") for col in LIBRARY_COLUMNS})


def add_song(
    title: str,
    artist: str = "",
    language: str = "",
    tags: str = "",
    filename: str = "",
    youtube_url: str = "",
    duration: Any = "",
) -> Dict[str, str]:
    """Add a new song entry to library.csv and return it."""
    row = {
        "id": uuid.uuid4().hex[:8],
        "title": title.strip(),
        "artist": artist.strip(),
        "language": language.strip(),
        "tags": _normalize_tags(tags),
        "filename": filename.strip(),
        "youtube_url": youtube_url.strip(),
        "duration": str(duration if duration is not None else ""),
        "added_date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    rows = read_library()
    rows.append(row)
    write_library(rows)
    return row


def get_song_by_id(song_id: str) -> Optional[Dict[str, str]]:
    """Find a song by its exact ID."""
    target = song_id.strip()
    for row in read_library():
        if row.get("id") == target:
            return row
    return None


def search_songs(keyword: str) -> List[Dict[str, str]]:
    """Search songs by keyword across title, artist, language, tags, and filename."""
    q = keyword.strip().lower()
    if not q:
        return read_library()
    results = []
    for row in read_library():
        haystack = " ".join(
            [
                row.get("id", ""),
                row.get("title", ""),
                row.get("artist", ""),
                row.get("language", ""),
                row.get("tags", ""),
                row.get("filename", ""),
            ]
        ).lower()
        if q in haystack:
            results.append(row)
    return results


def add_tags(song_id: str, new_tags: str) -> Optional[Dict[str, str]]:
    """Append comma-separated tags to a song in library.csv."""
    rows = read_library()
    target = song_id.strip()
    updated = None
    for row in rows:
        if row.get("id") == target:
            existing = [t.strip() for t in row.get("tags", "").split(",") if t.strip()]
            incoming = [t.strip() for t in new_tags.split(",") if t.strip()]
            merged = list(dict.fromkeys(existing + incoming))
            row["tags"] = ",".join(merged)
            updated = row
            break
    if updated is not None:
        write_library(rows)
    return updated


def update_song_metadata(
    song_id: str,
    title: str = "",
    artist: str = "",
    language: str = "",
    tags: str = "",
) -> Optional[Dict[str, str]]:
    """Update non-empty metadata fields for a song in library.csv."""
    rows = read_library()
    target = song_id.strip()
    updated = None
    for row in rows:
        if row.get("id") == target:
            if title.strip():
                row["title"] = title.strip()
            if artist.strip():
                row["artist"] = artist.strip()
            if language.strip():
                row["language"] = language.strip()
            if tags.strip():
                row["tags"] = _normalize_tags(tags)
            updated = row
            break
    if updated is not None:
        write_library(rows)
    return updated


def _normalize_tags(tags: str) -> str:
    parts = [t.strip() for t in tags.split(",") if t.strip()]
    return ",".join(dict.fromkeys(parts))
