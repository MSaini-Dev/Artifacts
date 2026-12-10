"""Resolve desktop destinations to the current user's actual desktop."""

import os
import re
from pathlib import Path


def desktop_directory() -> Path:
    if os.name != "nt":
        return (Path.home() / "Desktop").resolve()

    import ctypes
    from ctypes import wintypes

    # CSIDL_DESKTOPDIRECTORY is the filesystem folder, including redirection.
    shell = ctypes.WinDLL("shell32")
    known_folder = shell.SHGetFolderPathW
    known_folder.argtypes = (
        wintypes.HWND, ctypes.c_int, wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
    )
    known_folder.restype = ctypes.c_long
    result = ctypes.create_unicode_buffer(260)
    if known_folder(None, 0x10, None, 0, result) != 0 or not result.value:
        raise OSError("Windows could not resolve the current user's Desktop folder")
    return Path(result.value).resolve()


def desktop_alias(path: str) -> Path | None:
    """Recognize Desktop-relative paths and the mistaken Unix root Desktop alias."""
    normalized = path.strip().replace("\\", "/")
    match = re.fullmatch(
        r"(?:(?:~/|\./)|(?:(?:[a-z]:)?/root/))?desktop(?:/(.*))?",
        normalized,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    relative = match.group(1) or ""
    if any(part == ".." or ":" in part for part in relative.split("/")) or relative.startswith("/"):
        raise ValueError("Desktop destination must stay inside the Windows Desktop folder")
    root = desktop_directory()
    destination = (root / relative).resolve()
    if not destination.is_relative_to(root):
        raise ValueError("Desktop destination must stay inside the Desktop folder")
    return destination
