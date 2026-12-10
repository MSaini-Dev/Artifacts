"""
Persistent Terminal Runtime for Arya (Windows PowerShell & Unix Bash).

Maintains cwd, environment variables, timeouts, output truncation,
streaming events, and background process management.
"""

from __future__ import annotations

import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple
from uuid import uuid4

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 60
MAX_OUTPUT_CHARS = 50000


def truncate_head_tail(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> str:
    """Truncate long text retaining both the beginning and the end."""
    if len(text) <= max_chars:
        return text
    half = max_chars // 2 - 50
    head = text[:half]
    tail = text[-half:]
    omitted = len(text) - len(head) - len(tail)
    return f"{head}\n\n[... {omitted} characters truncated ...]\n\n{tail}"


class PersistentTerminalSession:
    """
    A persistent interactive shell session (PowerShell on Windows, bash on Unix).
    Preserves working directory and environment across consecutive commands.
    """

    def __init__(
        self,
        session_id: str = "default",
        initial_cwd: Optional[str] = None,
        base_cwd: Optional[str] = None,
    ):
        self.session_id = session_id
        effective_cwd = initial_cwd or base_cwd or Path.cwd()
        self.cwd = str(Path(effective_cwd).resolve())
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._shell_cmd = self._detect_shell()
        self._start_shell()

    def _detect_shell(self) -> list[str]:
        if os.name == "nt":
            # Prefer pwsh (PowerShell 7+) if installed, else powershell.exe
            if shutil.which("pwsh"):
                return ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
            return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
        bash = shutil.which("bash") or "/bin/bash"
        return [bash, "--norc", "--noprofile"]

    def _start_shell(self):
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            self._proc = subprocess.Popen(
                self._shell_cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
            )
        except Exception:
            logger.exception("Failed to start persistent shell session %s", self.session_id)
            self._proc = None

    def execute(
        self,
        command: str,
        timeout: int = DEFAULT_TIMEOUT_S,
        cwd: Optional[str] = None,
        on_chunk: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """Execute a command within the persistent session."""
        with self._lock:
            if cwd:
                self.cwd = str(Path(cwd).resolve())

            # If shell died, restart
            if self._proc is None or self._proc.poll() is not None:
                self._start_shell()

            if self._proc is None:
                # Fallback to direct subprocess if interactive shell cannot start
                return self._execute_fallback(command, timeout=timeout, cwd=self.cwd)

            token = f"ARYA_SENTINEL_{uuid4().hex[:12]}"
            is_win = os.name == "nt"

            if is_win:
                wrapped_cmd = (
                    f"Set-Location -LiteralPath '{self.cwd}'; "
                    f"$ErrorActionPreference = 'Continue'; "
                    f"{command}\n"
                    f"$__ec = $LASTEXITCODE; if ($null -eq $__ec) {{ $__ec = 0 }}; "
                    f"[Console]::Out.Flush(); [Console]::Error.Flush(); "
                    f"Write-Host '{token}_EXIT:' $__ec; "
                    f"Write-Host '{token}_CWD:' (Get-Location).Path\n"
                )
            else:
                wrapped_cmd = (
                    f"cd '{self.cwd}' && {command}\n"
                    f"__ec=$?; echo \"{token}_EXIT: $__ec\"; echo \"{token}_CWD: $(pwd)\"\n"
                )

            stdout_chunks: list[str] = []
            stderr_chunks: list[str] = []
            done_event = threading.Event()
            exit_code_box = [0]
            new_cwd_box = [self.cwd]

            def read_stream(stream, chunks_list, is_stdout: bool):
                try:
                    for line in iter(stream.readline, ""):
                        if not line:
                            break
                        if f"{token}_EXIT:" in line:
                            parts = line.split(f"{token}_EXIT:", 1)
                            if parts[0].strip():
                                chunks_list.append(parts[0])
                                if on_chunk and is_stdout:
                                    on_chunk(parts[0])
                            try:
                                exit_code_box[0] = int(parts[1].split()[0])
                            except (ValueError, IndexError):
                                exit_code_box[0] = 0
                            continue

                        if f"{token}_CWD:" in line:
                            parts = line.split(f"{token}_CWD:", 1)
                            if parts[0].strip():
                                chunks_list.append(parts[0])
                            new_cwd = parts[1].strip()
                            if new_cwd and Path(new_cwd).exists():
                                new_cwd_box[0] = new_cwd
                            done_event.set()
                            break

                        chunks_list.append(line)
                        if on_chunk and is_stdout:
                            on_chunk(line)
                except Exception:
                    pass

            t_out = threading.Thread(target=read_stream, args=(self._proc.stdout, stdout_chunks, True), daemon=True)
            t_err = threading.Thread(target=read_stream, args=(self._proc.stderr, stderr_chunks, False), daemon=True)
            t_out.start()
            t_err.start()

            try:
                self._proc.stdin.write(wrapped_cmd)
                self._proc.stdin.flush()
            except Exception as e:
                return {
                    "success": False,
                    "error": f"Failed writing to shell stdin: {e}",
                    "stdout": "",
                    "stderr": str(e),
                    "return_code": -1,
                    "cwd": self.cwd,
                    "command": command,
                }

            completed = done_event.wait(timeout=timeout)
            if not completed:
                # Command timed out
                self.terminate()
                self._start_shell()
                raw_out = "".join(stdout_chunks)
                raw_err = "".join(stderr_chunks)
                return {
                    "success": False,
                    "error": f"Command timed out after {timeout} seconds.",
                    "stdout": truncate_head_tail(raw_out),
                    "stderr": truncate_head_tail(raw_err),
                    "return_code": -1,
                    "cwd": self.cwd,
                    "command": command,
                }

            self.cwd = new_cwd_box[0]
            raw_out = "".join(stdout_chunks)
            raw_err = "".join(stderr_chunks)
            rc = exit_code_box[0]
            return {
                "success": rc == 0,
                "stdout": truncate_head_tail(raw_out),
                "stderr": truncate_head_tail(raw_err),
                "return_code": rc,
                "exit_code": rc,
                "cwd": self.cwd,
                "command": command,
            }

    def run(self, command: str, timeout: int = DEFAULT_TIMEOUT_S, cwd: Optional[str] = None) -> Any:
        res = self.execute(command, timeout=timeout, cwd=cwd)
        class TerminalResult:
            def __init__(self, data: Dict[str, Any]):
                self.success = data.get("success", False)
                self.stdout = data.get("stdout", "")
                self.stderr = data.get("stderr", "")
                self.return_code = data.get("return_code", 0)
                self.exit_code = data.get("return_code", 0)
                self.cwd = data.get("cwd", "")
                self.command = data.get("command", "")

            def __getitem__(self, item):
                return getattr(self, item)

            def get(self, item, default=None):
                return getattr(self, item, default)

        return TerminalResult(res)

    def close(self):
        with self._lock:
            if self._proc is not None:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
                self._proc = None

    def _execute_fallback(self, command: str, timeout: int, cwd: str) -> Dict[str, Any]:
        """Direct subprocess execution fallback."""
        try:
            shell_arg = ["powershell", "-NoProfile", "-Command", command] if os.name == "nt" else ["bash", "-c", command]
            proc = subprocess.Popen(
                shell_arg,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            stdout, stderr = proc.communicate(timeout=timeout)
            return {
                "success": proc.returncode == 0,
                "stdout": truncate_head_tail(stdout),
                "stderr": truncate_head_tail(stderr),
                "return_code": proc.returncode,
                "cwd": cwd,
                "command": command,
            }
        except subprocess.TimeoutExpired:
            proc.kill()
            return {
                "success": False,
                "error": f"Command timed out after {timeout} seconds.",
                "stdout": "",
                "stderr": "",
                "return_code": -1,
                "cwd": cwd,
                "command": command,
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "stdout": "",
                "stderr": str(e),
                "return_code": -1,
                "cwd": cwd,
                "command": command,
            }

    def terminate(self):
        with self._lock:
            if self._proc:
                try:
                    self._proc.kill()
                except Exception:
                    pass
                self._proc = None


# ---------------------------------------------------------------------------
# Session Manager & Background Process Tracking
# ---------------------------------------------------------------------------

_sessions: Dict[str, PersistentTerminalSession] = {}
_session_lock = threading.Lock()
_bg_processes: Dict[int, Tuple[subprocess.Popen, list[str]]] = {}
_bg_lock = threading.Lock()


def get_terminal_session(session_id: str = "default", cwd: Optional[str] = None) -> PersistentTerminalSession:
    """Retrieve or create a persistent terminal session."""
    with _session_lock:
        if session_id not in _sessions:
            _sessions[session_id] = PersistentTerminalSession(session_id=session_id, initial_cwd=cwd)
        elif cwd:
            _sessions[session_id].cwd = str(Path(cwd).resolve())
        return _sessions[session_id]


def terminal_run(
    command: str,
    timeout: int = DEFAULT_TIMEOUT_S,
    cwd: Optional[str] = None,
    session_id: str = "default",
) -> Dict[str, Any]:
    """Execute a command in the persistent terminal session."""
    session = get_terminal_session(session_id=session_id, cwd=cwd)
    return session.execute(command, timeout=timeout)


def start_process(command: str, cwd: Optional[str] = None) -> Dict[str, Any]:
    """Start an asynchronous background process."""
    working_dir = str(Path(cwd).resolve()) if cwd else os.getcwd()
    try:
        is_win = os.name == "nt"
        shell_cmd = ["powershell", "-NoProfile", "-Command", command] if is_win else ["bash", "-c", command]
        proc = subprocess.Popen(
            shell_cmd,
            cwd=working_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        logs: list[str] = []

        def capture(stream):
            try:
                for line in iter(stream.readline, ""):
                    logs.append(line)
            except Exception:
                pass

        threading.Thread(target=capture, args=(proc.stdout,), daemon=True).start()
        threading.Thread(target=capture, args=(proc.stderr,), daemon=True).start()

        with _bg_lock:
            _bg_processes[proc.pid] = (proc, logs)

        return {
            "success": True,
            "pid": proc.pid,
            "command": command,
            "status": "running",
            "cwd": working_dir,
        }
    except Exception as exc:
        return {"success": False, "error": str(exc), "command": command}


def read_process_output(pid: int) -> Dict[str, Any]:
    """Read output logs accumulated so far from a background process."""
    with _bg_lock:
        entry = _bg_processes.get(pid)
        if not entry:
            return {"success": False, "error": f"No background process found with PID {pid}"}
        proc, logs = entry
        is_running = proc.poll() is None
        output = "".join(logs)
        return {
            "success": True,
            "pid": pid,
            "running": is_running,
            "return_code": proc.returncode,
            "output": truncate_head_tail(output),
        }


def stop_process(pid: int) -> Dict[str, Any]:
    """Stop/kill a running background process."""
    with _bg_lock:
        entry = _bg_processes.get(pid)
        if not entry:
            # Try system kill
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
                else:
                    os.kill(pid, 9)
                return {"success": True, "pid": pid, "message": "Killed via system process tool."}
            except Exception as e:
                return {"success": False, "error": f"Process not found or cannot kill: {e}"}

        proc, _ = entry
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                proc.kill()
            return {"success": True, "pid": pid, "status": "terminated"}
        except Exception as exc:
            return {"success": False, "error": str(exc)}
