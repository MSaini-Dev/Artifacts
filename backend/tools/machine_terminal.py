"""
Machine terminal tools registered in the tool registry.
Delegates to backend.runtime.terminal.
"""

from typing import Any, Dict, Optional
from backend.runtime.terminal import terminal_run, start_process, read_process_output, stop_process

TOOL_META = {
    "description": "Execute a terminal/PowerShell command on the host machine in a persistent session.",
    "parameter": {
        "command": {"required": True, "type": "str", "description": "The command line string to execute."},
        "timeout": {"required": False, "type": "int", "default": 60, "description": "Timeout in seconds."},
        "cwd": {"required": False, "type": "str", "default": None, "description": "Working directory."},
    },
    "return": {"type": "dict"}
}


def machine_terminal_run(command: str, timeout: int = 60, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Execute a command in Arya's persistent terminal session."""
    return terminal_run(command=command, timeout=timeout, cwd=cwd)


def machine_start_background_process(command: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Start an asynchronous background process on the host machine."""
    return start_process(command=command, cwd=cwd)


def machine_read_process_output(pid: int) -> Dict[str, Any]:
    """Read output logs accumulated so far from a running background process."""
    return read_process_output(pid=pid)


def machine_stop_process(pid: int) -> Dict[str, Any]:
    """Stop or kill a running process by PID."""
    return stop_process(pid=pid)
