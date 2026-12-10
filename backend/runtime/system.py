"""
System and Host Control Runtime for Arya.

Provides process enumeration/termination, application and path launching,
system information, and installed application inventory.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.agent.permissions import resolve_path


def system_info() -> Dict[str, Any]:
    """Retrieve host machine and operating system details."""
    return {
        "os": os.name,
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "python_version": platform.python_version(),
        "user_home": str(Path.home()),
        "current_directory": os.getcwd(),
    }


def process_list() -> List[Dict[str, Any]]:
    """Enumerate running processes with PID, name, and memory/status if available."""
    processes: List[Dict[str, Any]] = []
    try:
        if os.name == "nt":
            output = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", "Get-Process | Select-Object -Property Id, ProcessName, WorkingSet64 | ConvertTo-Json -Compress"],
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            import json
            data = json.loads(output)
            if isinstance(data, dict):
                data = [data]
            for item in data:
                processes.append({
                    "pid": item.get("Id"),
                    "name": item.get("ProcessName"),
                    "working_set_bytes": item.get("WorkingSet64"),
                })
        else:
            output = subprocess.check_output(
                ["ps", "-eo", "pid,comm,%mem"],
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            lines = output.strip().splitlines()[1:]
            for line in lines:
                parts = line.split(None, 2)
                if len(parts) >= 2:
                    processes.append({
                        "pid": int(parts[0]),
                        "name": parts[1],
                        "mem_percent": parts[2] if len(parts) > 2 else "",
                    })
    except Exception as exc:
        processes.append({"error": f"Failed enumerating processes: {exc}"})
    return processes[:300]


def process_stop(pid: int) -> Dict[str, Any]:
    """Terminate a process by PID."""
    try:
        if os.name == "nt":
            cmd = ["taskkill", "/F", "/T", "/PID", str(pid)]
        else:
            cmd = ["kill", "-9", str(pid)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return {
            "success": result.returncode == 0,
            "pid": pid,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    except Exception as exc:
        return {"success": False, "pid": pid, "error": str(exc)}


def open_path(path: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Open a file or directory using the host default application."""
    p = resolve_path(path, cwd)
    if not p.exists():
        return {"success": False, "error": f"Path does not exist: {p}", "path": str(p)}

    try:
        if os.name == "nt":
            os.startfile(str(p))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p)])
        return {"success": True, "path": str(p), "message": f"Opened {p.name} with default handler"}
    except Exception as exc:
        return {"success": False, "error": str(exc), "path": str(p)}


def open_app(app_name: str) -> Dict[str, Any]:
    """Launch an application on the host machine."""
    name = app_name.strip()
    try:
        if os.name == "nt":
            # PowerShell Start-Process handles app names, protocol handlers, and executables
            subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", f"Start-Process '{name}'"],
                shell=False,
            )
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", name])
        else:
            subprocess.Popen([name])
        return {"success": True, "app_name": name, "message": f"Requested launch of {name}"}
    except Exception as exc:
        return {"success": False, "app_name": name, "error": str(exc)}


def list_installed_apps() -> List[Dict[str, Any]]:
    """List installed applications on the host machine."""
    apps: List[Dict[str, Any]] = []
    if os.name == "nt":
        # Check via PowerShell Get-StartApps or winget
        try:
            cmd = "Get-StartApps | Select-Object -Property Name, AppID | ConvertTo-Json -Compress"
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", cmd],
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            import json
            data = json.loads(out)
            if isinstance(data, dict):
                data = [data]
            for item in data:
                apps.append({
                    "name": item.get("Name"),
                    "app_id": item.get("AppID"),
                })
        except Exception:
            pass
    return apps[:300]
