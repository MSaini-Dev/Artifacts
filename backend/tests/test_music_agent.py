"""Tests for the personal music management agent ('music')."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from backend.music import downloader, library, playlists
from backend.tools import music_tools


@pytest.fixture(autouse=True)
def isolated_music_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ARYA_MUSIC_DIR", str(tmp_path / "music"))
    yield tmp_path / "music"


def test_library_add_search_tags_and_update():
    song = library.add_song(
        title="Kesariya",
        artist="Arijit Singh",
        language="Hindi",
        tags="romantic,chill",
        filename="Kesariya.mp3",
        youtube_url="https://youtu.be/example1",
        duration=268,
    )
    assert song["id"]
    assert (library.get_music_root() / "library.csv").exists()

    all_songs = music_tools.music_list_songs()
    assert len(all_songs) == 1
    assert all_songs[0]["title"] == "Kesariya"

    hits = music_tools.music_search("arijit")
    assert len(hits) == 1

    updated = music_tools.music_add_tags(song["id"], "party,chill")
    assert updated["tags"] == "romantic,chill,party"

    updated2 = music_tools.music_update_metadata(song["id"], language="Hindi/Urdu")
    assert updated2["language"] == "Hindi/Urdu"


def test_playlists_crud_and_search_add():
    s1 = library.add_song(title="Blinding Lights", artist="The Weeknd", filename="bl.mp3")
    s2 = library.add_song(title="Levitating", artist="Dua Lipa", filename="lev.mp3")

    msg = music_tools.music_create_playlist("party")
    assert "party" in msg

    res1 = music_tools.music_add_to_playlist("party", s1["id"])
    assert res1["status"] == "added"

    res2 = music_tools.music_add_to_playlist("party", "Dua Lipa")
    assert res2["status"] == "added"
    assert res2["song_id"] == s2["id"]

    pl_list = music_tools.music_list_playlists()
    assert len(pl_list) == 1
    assert pl_list[0]["name"] == "party"
    assert pl_list[0]["song_count"] == 2

    items = music_tools.music_show_playlist("party")
    assert [i["title"] for i in items] == ["Blinding Lights", "Levitating"]

    music_tools.music_remove_from_playlist("party", s1["id"])
    assert len(music_tools.music_show_playlist("party")) == 1

    music_tools.music_rename_playlist("party", "gym")
    assert music_tools.music_list_playlists()[0]["name"] == "gym"

    music_tools.music_delete_playlist("gym")
    assert music_tools.music_list_playlists() == []


def test_download_from_youtube_mocked(isolated_music_dir):
    fake_ydl = MagicMock()
    fake_ydl.__enter__.return_value = fake_ydl
    fake_ydl.extract_info.return_value = {
        "title": "Test Track",
        "artist": "Test Artist",
        "duration": 200,
    }
    fake_ydl.prepare_filename.return_value = str(isolated_music_dir / "songs" / "Test Track.webm")

    with patch("yt_dlp.YoutubeDL", return_value=fake_ydl) as ydl_cls:
        res = downloader.download_from_youtube("https://youtu.be/test", quality="320")

    opts = ydl_cls.call_args[0][0]
    assert opts["writethumbnail"] is True
    assert opts["postprocessors"][0]["preferredcodec"] == "mp3"
    assert opts["postprocessors"][0]["preferredquality"] == "320"
    assert res["song"]["title"] == "Test Track"
    assert res["song"]["filename"] == "Test Track.mp3"
    assert res["missing_fields"] == ["language", "tags"]
