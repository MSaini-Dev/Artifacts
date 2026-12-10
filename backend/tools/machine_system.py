"""
Machine system tools registered in the tool registry.
Delegates to backend.runtime.system.
"""

from typing import Any, Dict, List, Optional
from backend.runtime.system import (
    system_info as _system_info,
    process_list as _process_list,
    process_stop as _process_stop,
    open_path as _open_path,
    open_app as _open_app,
    list_installed_apps as _list_installed_apps,
)


def machine_system_info() -> Dict[str, Any]:
    """Retrieve host machine and operating system details."""
    return _system_info()


def machine_process_list() -> List[Dict[str, Any]]:
    """Enumerate running processes with PID, name, and resource info."""
    return _process_list()


def machine_process_stop(pid: int) -> Dict[str, Any]:
    """Terminate a running process by PID."""
    return _process_stop(pid=pid)


def machine_open_path(path: str) -> Dict[str, Any]:
    """Open a file or directory using the host default application."""
    return _open_path(path=path)


def machine_open_app(app_name: str) -> Dict[str, Any]:
    """Launch an application on the host machine."""
    return _open_app(app_name=app_name)


def machine_list_installed_apps() -> List[Dict[str, Any]]:
    """List installed applications on the host machine."""
    return _list_installed_apps()
