"""
Filesystem Runtime for Arya.

Provides full-featured file and directory operations across the host filesystem.
Paths are evaluated against the Permission Policy at the Tool Gateway level.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.agent.permissions import resolve_path


def read_file(
    path: str,
    offset: int = 0,
    limit: Optional[int] = None,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    """Read a text file with optional line offset (0-indexed) and limit."""
    p = resolve_path(path, cwd)
    if not p.exists():
        return {"success": False, "error": f"File not found: {p}", "path": str(p)}
    if not p.is_file():
        return {"success": False, "error": f"Path is not a regular file: {p}", "path": str(p)}

    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        total_lines = len(lines)
        start = max(0, offset)
        end = (start + limit) if limit is not None else total_lines
        selected = lines[start:end]

        return {
            "success": True,
            "path": str(p),
            "content": "".join(selected),
            "total_lines": total_lines,
            "offset": start,
            "limit": limit,
            "lines_returned": len(selected),
        }
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def write_file(
    path: str,
    content: str,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    """Write or overwrite content to a file. Creates parent directories automatically."""
    p = resolve_path(path, cwd)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        return {
            "success": True,
            "path": str(p),
            "bytes_written": len(content.encode("utf-8")),
            "message": f"Successfully wrote {len(content)} characters to {p.name}",
        }
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def edit_file(
    path: str,
    old: str,
    new: str,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    """Replace an exact string in a file with new content."""
    p = resolve_path(path, cwd)
    if not p.exists() or not p.is_file():
        return {"success": False, "error": f"File not found: {p}", "path": str(p)}

    try:
        content = p.read_text(encoding="utf-8", errors="replace")
        if old not in content:
            return {
                "success": False,
                "error": "Target string 'old' was not found in file.",
                "path": str(p),
            }

        count = content.count(old)
        updated = content.replace(old, new)
        p.write_text(updated, encoding="utf-8")
        return {
            "success": True,
            "path": str(p),
            "replacements": count,
            "message": f"Replaced {count} occurrence(s) in {p.name}",
        }
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def list_dir(
    path: str = ".",
    max_depth: int = 2,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    """List directory contents up to a maximum depth."""
    p = resolve_path(path, cwd)
    if not p.exists():
        return {"success": False, "error": f"Directory not found: {p}", "path": str(p)}
    if not p.is_dir():
        return {"success": False, "error": f"Path is not a directory: {p}", "path": str(p)}

    entries: List[Dict[str, Any]] = []

    def scan(current_dir: Path, depth: int):
        if depth > max_depth:
            return
        try:
            for item in sorted(current_dir.iterdir()):
                rel = item.relative_to(p)
                is_directory = item.is_dir()
                size = item.stat().st_size if not is_directory else 0
                entries.append({
                    "name": item.name,
                    "relative_path": str(rel),
                    "is_dir": is_directory,
                    "size_bytes": size,
                    "modified": item.stat().st_mtime,
                })
                if is_directory and depth < max_depth:
                    scan(item, depth + 1)
        except PermissionError:
            pass
        except Exception:
            pass

    scan(p, 1)
    return {
        "success": True,
        "path": str(p),
        "total_entries": len(entries),
        "entries": entries[:500],  # cap listing size
    }


def make_dir(path: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Create a directory including any missing parent directories."""
    p = resolve_path(path, cwd)
    try:
        p.mkdir(parents=True, exist_ok=True)
        return {"success": True, "path": str(p), "message": f"Directory created: {p}"}
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def move_path(source: str, destination: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Move or rename a file or directory."""
    src = resolve_path(source, cwd)
    dst = resolve_path(destination, cwd)
    if not src.exists():
        return {"success": False, "error": f"Source does not exist: {src}"}

    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return {
            "success": True,
            "source": str(src),
            "destination": str(dst),
            "message": f"Moved {src.name} to {dst}",
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def copy_path(source: str, destination: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Copy a file or directory tree."""
    src = resolve_path(source, cwd)
    dst = resolve_path(destination, cwd)
    if not src.exists():
        return {"success": False, "error": f"Source does not exist: {src}"}

    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(str(src), str(dst), dirs_exist_ok=True)
        else:
            shutil.copy2(str(src), str(dst))
        return {
            "success": True,
            "source": str(src),
            "destination": str(dst),
            "message": f"Copied {src.name} to {dst}",
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def delete_path(path: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Delete a file or recursively remove a directory."""
    p = resolve_path(path, cwd)
    if not p.exists():
        return {"success": True, "message": "Target does not exist; already deleted.", "path": str(p)}

    try:
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
        return {"success": True, "path": str(p), "message": f"Deleted {p.name}"}
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def file_info(path: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Get metadata for a file or directory."""
    p = resolve_path(path, cwd)
    if not p.exists():
        return {"success": False, "error": f"Path not found: {p}", "path": str(p)}

    try:
        st = p.stat()
        return {
            "success": True,
            "path": str(p),
            "name": p.name,
            "is_dir": p.is_dir(),
            "is_file": p.is_file(),
            "is_symlink": p.is_symlink(),
            "size_bytes": st.st_size,
            "created": st.st_ctime,
            "modified": st.st_mtime,
        }
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def search_files(
    path: str = ".",
    pattern: str = "*",
    query: Optional[str] = None,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    """Search for files by glob pattern and optional text content match."""
    p = resolve_path(path, cwd)
    if not p.exists() or not p.is_dir():
        return {"success": False, "error": f"Directory not found: {p}", "path": str(p)}

    results: List[Dict[str, Any]] = []

    try:
        for root, _, files in os.walk(p):
            for file_name in files:
                if fnmatch.fnmatch(file_name, pattern):
                    full_p = Path(root) / file_name
                    match_info: Dict[str, Any] = {
                        "path": str(full_p),
                        "name": file_name,
                        "size": full_p.stat().st_size,
                    }
                    if query:
                        try:
                            text = full_p.read_text(encoding="utf-8", errors="ignore")
                            if query.lower() in text.lower():
                                match_info["matched_query"] = True
                                results.append(match_info)
                        except Exception:
                            continue
                    else:
                        results.append(match_info)

                    if len(results) >= 200:
                        break
            if len(results) >= 200:
                break

        return {"success": True, "path": str(p), "count": len(results), "matches": results}
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}
