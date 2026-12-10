"""Registered tools for the personal music management agent ('music')."""

from typing import Any, Dict, List

from backend.music import downloader, library, playlists


def music_download(
    youtube_url: str,
    quality: str = "192",
    language: str = "",
    tags: str = "",
) -> Dict[str, Any]:
    """Download audio from a YouTube URL into songs/ and register it in library.csv.

    Args:
        youtube_url: The YouTube video URL to download.
        quality: Audio quality ('96'/'low', '192'/'medium', '320'/'high', 'wav'/'lossless', 'm4a'/'aac').
        language: Optional language of the song (e.g. Hindi, English, Punjabi).
        tags: Optional comma-separated tags (e.g. party,happy,chill).
    """
    return downloader.download_from_youtube(
        youtube_url=youtube_url,
        quality=quality,
        language=language,
        tags=tags,
    )


def music_list_songs(limit: int = 50) -> List[Dict[str, str]]:
    """List songs in library.csv (up to `limit` rows)."""
    rows = library.read_library()
    return rows[: max(1, limit)]


def music_search(keyword: str) -> List[Dict[str, str]]:
    """Search library.csv by keyword across title, artist, language, tags, and filename."""
    return library.search_songs(keyword)


def music_add_tags(song_id: str, tags: str) -> Dict[str, Any]:
    """Add comma-separated tags to a song in library.csv."""
    updated = library.add_tags(song_id, tags)
    if updated is None:
        raise ValueError(f"Song ID '{song_id}' not found in library.csv.")
    return updated


def music_update_metadata(
    song_id: str,
    title: str = "",
    artist: str = "",
    language: str = "",
    tags: str = "",
) -> Dict[str, Any]:
    """Update metadata fields (title, artist, language, tags) for a song in library.csv."""
    updated = library.update_song_metadata(
        song_id=song_id,
        title=title,
        artist=artist,
        language=language,
        tags=tags,
    )
    if updated is None:
        raise ValueError(f"Song ID '{song_id}' not found in library.csv.")
    return updated


def music_create_playlist(name: str) -> str:
    """Create a new playlist CSV in playlists/."""
    return playlists.create_playlist(name)


def music_add_to_playlist(playlist_name: str, song_id_or_query: str) -> Dict[str, str]:
    """Add a song to a playlist by song ID or by searching title/artist."""
    return playlists.add_to_playlist(playlist_name, song_id_or_query)


def music_remove_from_playlist(playlist_name: str, song_id: str) -> str:
    """Remove a song from a playlist by song ID."""
    return playlists.remove_from_playlist(playlist_name, song_id)


def music_list_playlists() -> List[Dict[str, Any]]:
    """List all playlists in playlists/ with their song counts."""
    return playlists.list_playlists()


def music_show_playlist(playlist_name: str) -> List[Dict[str, str]]:
    """Show all songs inside a specific playlist with full metadata."""
    return playlists.show_playlist(playlist_name)


def music_rename_playlist(old_name: str, new_name: str) -> str:
    """Rename an existing playlist."""
    return playlists.rename_playlist(old_name, new_name)


def music_delete_playlist(playlist_name: str) -> str:
    """Delete a playlist CSV."""
    return playlists.delete_playlist(playlist_name)
