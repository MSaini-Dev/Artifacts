"""YouTube audio downloader using yt-dlp with quality selection and thumbnail embedding."""

from pathlib import Path
from typing import Any, Dict

from backend.music.library import add_song, get_songs_dir

QUALITY_PRESETS = {
    "low": ("mp3", "96"),
    "96": ("mp3", "96"),
    "medium": ("mp3", "192"),
    "192": ("mp3", "192"),
    "high": ("mp3", "320"),
    "320": ("mp3", "320"),
    "wav": ("wav", "0"),
    "lossless": ("wav", "0"),
    "m4a": ("m4a", "0"),
    "aac": ("m4a", "0"),
}


def download_from_youtube(
    youtube_url: str,
    quality: str = "192",
    language: str = "",
    tags: str = "",
) -> Dict[str, Any]:
    """Download audio from a YouTube URL, embed thumbnail/metadata, and add to library.csv."""
    import yt_dlp

    q_key = (quality or "192").strip().lower()
    if q_key not in QUALITY_PRESETS:
        raise ValueError(
            f"Unsupported quality '{quality}'. Choose from: 96/low, 192/medium, 320/high, wav/lossless, m4a/aac."
        )
    codec, bitrate = QUALITY_PRESETS[q_key]
    songs_dir = get_songs_dir()

    postprocessors = [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": codec,
            "preferredquality": bitrate,
        },
        {"key": "FFmpegMetadata", "add_metadata": True},
    ]
    # WAV does not support embedded cover art cleanly in all players; embed for mp3/m4a
    embed_thumb = codec in {"mp3", "m4a"}
    if embed_thumb:
        postprocessors.append({"key": "EmbedThumbnail"})

    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": str(songs_dir / "%(title)s.%(ext)s"),
        "writethumbnail": embed_thumb,
        "postprocessors": postprocessors,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(youtube_url, download=True)
        prepared = Path(ydl.prepare_filename(info))
        final_file = prepared.with_suffix(f".{codec}")

    title = info.get("track") or info.get("title") or final_file.stem
    artist = info.get("artist") or info.get("creator") or info.get("uploader") or ""
    duration = info.get("duration") or ""

    song = add_song(
        title=title,
        artist=artist,
        language=language,
        tags=tags,
        filename=final_file.name,
        youtube_url=youtube_url,
        duration=duration,
    )

    missing_fields = [k for k in ("language", "tags") if not song.get(k)]
    return {
        "song": song,
        "file_path": str(final_file),
        "quality": f"{codec} ({bitrate} kbps)" if bitrate != "0" else codec,
        "missing_fields": missing_fields,
    }
