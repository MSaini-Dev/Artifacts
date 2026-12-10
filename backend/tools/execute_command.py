"""
Powerful shell command execution tool.
Supports dense commands, longer timeouts, and clean output.
"""

import subprocess
import os
from typing import Optional

TOOL_NAME = "execute_command"

TOOL_META = {
    "description": (
        "Execute a shell command and return stdout, stderr, and return code. "
        "Prefer dense multi-command chains using &&, ;, pipes when safe. "
        "Use for running code, installing packages, checking status, git operations, etc."
    ),
    "parameter": {
        "command": {
            "required": True,
            "type": "str",
            "description": "The shell command to execute. Can be a dense chain of commands."
        },
        "timeout": {
            "required": False,
            "type": "int",
            "default": 60,
            "description": "Timeout in seconds (default 60)."
        },
        "cwd": {
            "required": False,
            "type": "str",
            "default": None,
            "description": "Working directory for the command."
        }
    },
    "return": {"type": "dict"}
}


def execute_command(command: str, timeout: int = 60, cwd: Optional[str] = None) -> dict:
    """
    Execute a shell command and return structured result.
    Delegates to the persistent terminal runtime.
    """
    from backend.runtime.terminal import terminal_run

    res = terminal_run(command=command, timeout=timeout, cwd=cwd)
    return {
        "success": res.get("success", False),
        "stdout": res.get("stdout", ""),
        "stderr": res.get("stderr", ""),
        "return_code": res.get("return_code", -1),
        "command": command,
        "error": res.get("error"),
    }
