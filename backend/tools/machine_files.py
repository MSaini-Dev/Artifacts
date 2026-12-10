"""
Machine filesystem tools registered in the tool registry.
Delegates to backend.runtime.files.
"""

from typing import Any, Dict, Optional
from backend.runtime.files import (
    read_file as _read_file,
    write_file as _write_file,
    edit_file as _edit_file,
    list_dir as _list_dir,
    make_dir as _make_dir,
    move_path as _move_path,
    copy_path as _copy_path,
    delete_path as _delete_path,
    file_info as _file_info,
    search_files as _search_files,
)


def machine_read_file(path: str, offset: int = 0, limit: Optional[int] = None) -> Dict[str, Any]:
    """Read a text file with optional line offset and limit."""
    return _read_file(path=path, offset=offset, limit=limit)


def machine_write_file(path: str, content: str) -> Dict[str, Any]:
    """Write or overwrite content to a file. Creates parent directories automatically."""
    return _write_file(path=path, content=content)


def machine_edit_file(path: str, old: str, new: str) -> Dict[str, Any]:
    """Replace an exact string in a file with new content."""
    return _edit_file(path=path, old=old, new=new)


def machine_list_dir(path: str = ".", max_depth: int = 2) -> Dict[str, Any]:
    """List directory contents up to a maximum depth."""
    return _list_dir(path=path, max_depth=max_depth)


def machine_make_dir(path: str) -> Dict[str, Any]:
    """Create a directory including any missing parent directories."""
    return _make_dir(path=path)


def machine_move_path(source: str, destination: str) -> Dict[str, Any]:
    """Move or rename a file or directory to an exact, unused local path."""
    from backend.agent.permissions import resolve_path

    target = resolve_path(destination)
    if target.exists():
        return {"success": False, "error": f"Destination already exists: {target}"}
    result = _move_path(source=source, destination=str(target))
    if result.get("success") and not target.exists():
        return {"success": False, "error": f"Move could not be verified: {target}"}
    return result


def machine_copy_path(source: str, destination: str) -> Dict[str, Any]:
    """Copy a file or directory tree."""
    return _copy_path(source=source, destination=destination)


def machine_delete_path(path: str) -> Dict[str, Any]:
    """Delete a file or recursively remove a directory."""
    return _delete_path(path=path)


def machine_file_info(path: str) -> Dict[str, Any]:
    """Get metadata for a file or directory."""
    return _file_info(path=path)


def machine_search_files(path: str = ".", pattern: str = "*", query: Optional[str] = None) -> Dict[str, Any]:
    """Search for files matching glob pattern and optional content query."""
    return _search_files(path=path, pattern=pattern, query=query)
