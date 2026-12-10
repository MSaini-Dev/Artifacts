"""
Permission Policy, Risk Classification, Approval Broker, Audit, and Undo Points.

Implements the zero-trust / least-privilege security model for Arya.
Handles risk classification for PowerShell and bash/cmd commands, file paths,
trust modes (auto_safe, ask_all, full_access), approval brokerage, and safe undo points.
"""

from __future__ import annotations

import fnmatch
import contextvars
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from uuid import uuid4

logger = logging.getLogger(__name__)

_authorized_tool_calls: contextvars.ContextVar[frozenset[str]] = contextvars.ContextVar(
    "arya_authorized_tool_calls", default=frozenset()
)


@contextmanager
def authorize_tool_call(tool_name: str):
    """Mark a tool invocation as having passed the central permission gateway."""
    current = _authorized_tool_calls.get()
    token = _authorized_tool_calls.set(current | {str(tool_name).strip().lower()})
    try:
        yield
    finally:
        _authorized_tool_calls.reset(token)


def tool_call_is_authorized(tool_name: str) -> bool:
    return str(tool_name).strip().lower() in _authorized_tool_calls.get()

# ---------------------------------------------------------------------------
# Risk Classes & Levels
# ---------------------------------------------------------------------------

class RiskClass:
    READ = "READ"
    WRITE = "WRITE"
    EXECUTE = "EXECUTE"
    DELETE = "DELETE"
    NETWORK = "NETWORK"
    PROCESS = "PROCESS"
    ELEVATED = "ELEVATED"
    SECRET = "SECRET"
    DESKTOP = "DESKTOP"
    UNKNOWN = "UNKNOWN"


class RiskLevel:
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class Decision:
    ALLOW = "ALLOW"
    ASK = "ASK"
    DENY = "DENY"


class DecidedBy:
    POLICY = "policy"
    USER = "user"
    TIMEOUT = "timeout"
    RULE = "rule"
    NEVER_LIST = "never_list"


@dataclass
class Risk:
    classes: Set[str] = field(default_factory=set)
    level: str = RiskLevel.LOW
    reasons: List[str] = field(default_factory=list)
    paths: List[str] = field(default_factory=list)
    is_never: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "classes": sorted(list(self.classes)),
            "level": self.level,
            "reasons": self.reasons,
            "paths": self.paths,
            "is_never": self.is_never,
        }


# ---------------------------------------------------------------------------
# Settings & Configuration Helpers
# ---------------------------------------------------------------------------

class TrustMode:
    AUTO_SAFE = "auto_safe"
    ASK_ALL = "ask_all"
    FULL_ACCESS = "full_access"

    @classmethod
    def all(cls) -> List[str]:
        return [cls.AUTO_SAFE, cls.ASK_ALL, cls.FULL_ACCESS]


DEFAULT_TRUST_MODE = TrustMode.AUTO_SAFE
DEFAULT_APPROVAL_TIMEOUT_S = 120
DEFAULT_MAX_UNDO_SIZE_BYTES = 500 * 1024 * 1024  # 500 MB


def get_trust_mode() -> str:
    return os.environ.get("ARYA_TRUST_MODE", DEFAULT_TRUST_MODE).strip().lower()


def set_trust_mode(mode: str) -> None:
    cleaned = str(mode).strip().lower()
    if cleaned not in TrustMode.all():
        raise ValueError(f"Invalid trust mode '{mode}'. Choose from: {TrustMode.all()}")
    os.environ["ARYA_TRUST_MODE"] = cleaned


def set_allowed_roots(roots: List[str]) -> None:
    os.environ["ARYA_ALLOWED_ROOTS"] = os.pathsep.join(str(r).strip() for r in roots if str(r).strip())


def get_remote_trust_mode() -> str:
    return os.environ.get("ARYA_REMOTE_TRUST_MODE", "ask_all").strip().lower()


def get_approval_timeout_seconds() -> int:
    try:
        return int(os.environ.get("ARYA_APPROVAL_TIMEOUT_S", str(DEFAULT_APPROVAL_TIMEOUT_S)))
    except ValueError:
        return DEFAULT_APPROVAL_TIMEOUT_S


def get_allowed_roots() -> List[Path]:
    """Return canonical list of directories where writes are auto-allowed in auto_safe."""
    configured = os.environ.get("ARYA_ALLOWED_ROOTS", "")
    roots: List[Path] = []
    if configured:
        for p in configured.split(os.pathsep):
            cleaned = p.strip()
            if cleaned:
                roots.append(Path(os.path.expandvars(os.path.expanduser(cleaned))).resolve())
    else:
        # Default allowed roots: workspace, Downloads, Documents, Desktop, temp
        workspace = Path.cwd().resolve()
        roots.append(workspace)
        user_home = Path.home().resolve()
        roots.append((user_home / "Downloads").resolve())
        roots.append((user_home / "Documents").resolve())
        from backend.runtime.desktop import desktop_directory
        roots.append(desktop_directory())
        roots.append(Path(tempfile.gettempdir()).resolve())
    return roots


def get_never_paths() -> List[str]:
    configured = os.environ.get("ARYA_NEVER_PATHS", "")
    paths = [p.strip() for p in configured.split(os.pathsep) if p.strip()]
    return paths


# ---------------------------------------------------------------------------
# Redaction of Secrets & Credentials
# ---------------------------------------------------------------------------

_SECRET_KEY_PATTERN = re.compile(
    r"(?i)(api[_-]?key|secret|token|password|auth|authorization|credential|passphrase|private[_-]?key)"
)
_TOKEN_VAL_PATTERN = re.compile(
    r"(?i)\b(Bearer\s+[A-Za-z0-9\-._~+/]+=*|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"
)


def redact_secrets(data: Any) -> Any:
    """Recursively redact keys and string values that appear to contain secrets."""
    if isinstance(data, dict):
        redacted = {}
        for k, v in data.items():
            if _SECRET_KEY_PATTERN.search(str(k)):
                redacted[k] = "[REDACTED]"
            else:
                redacted[k] = redact_secrets(v)
        return redacted
    elif isinstance(data, list):
        return [redact_secrets(item) for item in data]
    elif isinstance(data, str):
        return _TOKEN_VAL_PATTERN.sub("[REDACTED_TOKEN]", data)
    return data


# ---------------------------------------------------------------------------
# Path Resolution & Critical Path Checks
# ---------------------------------------------------------------------------

def resolve_path(path_str: str, base_cwd: Optional[str] = None) -> Path:
    """Resolve a path with Windows and Unix env vars, ~, and base directory."""
    raw = str(path_str).strip().strip("'\"")
    # Windows env var expansion %VAR% and PowerShell $env:VAR
    expanded = os.path.expandvars(raw)
    expanded = re.sub(r"\$env:([A-Za-z0-9_]+)", lambda m: os.environ.get(m.group(1), ""), expanded)
    expanded = os.path.expanduser(expanded)
    from backend.runtime.desktop import desktop_alias

    alias = desktop_alias(expanded)
    if alias is not None:
        return alias
    p = Path(expanded)
    if not p.is_absolute():
        cwd = Path(base_cwd).resolve() if base_cwd else Path.cwd().resolve()
        p = cwd / p
    try:
        return p.resolve()
    except Exception:
        return p.absolute()


def is_path_inside(child: Path, parent: Path) -> bool:
    try:
        child_res = child.resolve()
        parent_res = parent.resolve()
        return child_res == parent_res or parent_res in child_res.parents
    except Exception:
        return False


def is_critical_system_path(resolved_path: Path) -> Tuple[bool, str]:
    """Check whether a path targets critical OS or credential directories."""
    norm = str(resolved_path).lower()

    # Never paths configured by user
    for np in get_never_paths():
        if np:
            np_res = resolve_path(np)
            if is_path_inside(resolved_path, np_res):
                return True, f"Matches configured ARYA_NEVER_PATHS: {np}"

    # Critical Windows paths
    windir = os.environ.get("SystemRoot") or "C:\\Windows"
    windir_path = Path(windir).resolve()
    if is_path_inside(resolved_path, windir_path):
        return True, "Inside Windows System directory"

    prog_files = os.environ.get("ProgramFiles") or "C:\\Program Files"
    if is_path_inside(resolved_path, Path(prog_files).resolve()):
        return True, "Inside Program Files directory"

    prog_files_x86 = os.environ.get("ProgramFiles(x86)") or "C:\\Program Files (x86)"
    if is_path_inside(resolved_path, Path(prog_files_x86).resolve()):
        return True, "Inside Program Files (x86) directory"

    # User credential locations
    user_home = Path.home().resolve()
    ssh_dir = user_home / ".ssh"
    if is_path_inside(resolved_path, ssh_dir):
        return True, "Inside SSH configuration directory"

    aws_dir = user_home / ".aws"
    if is_path_inside(resolved_path, aws_dir):
        return True, "Inside AWS credentials directory"

    # Sensitive credential files
    name = resolved_path.name.lower()
    if name in (".env", "id_rsa", "id_ed25519", "credentials.json", "token.json"):
        return True, f"Sensitive credential file: {name}"

    # Browser credential / profile locations
    if any(k in norm for k in ("appdata\\local\\google\\chrome\\user data", "appdata\\roaming\\mozilla\\firefox\\profiles")):
        return True, "Inside browser user data/profile directory"

    return False, ""


# ---------------------------------------------------------------------------
# Command Parsing & Command Classification
# ---------------------------------------------------------------------------

_DELETE_CMD_PATTERN = re.compile(
    r"(?i)\b(remove-item|del|erase|rm|rmdir|rd|unlink)\b"
)
_PROCESS_KILL_PATTERN = re.compile(
    r"(?i)\b(stop-process|taskkill|kill|killall|pkill)\b"
)
_DISK_DESTRUCTIVE_PATTERN = re.compile(
    r"(?i)\b(format\s+[a-z]:|diskpart|mkfs|dd\s+if=)"
)
_NEVER_DELETE_PATTERN = re.compile(
    r"(?i)\b(remove-item|rm|del|rmdir|rd)\b.*"
    r"(\b[a-z]:\\windows|\b[a-z]:\\system32|c:\\windows|\/etc|\/system|\/bin|\/usr|\s+\/\s*$|\s+\/\*|\b[a-z]:\\?$)"
)
_REGISTRY_MUTATE_PATTERN = re.compile(
    r"(?i)\b(reg\s+(add|delete|import)|set-itemproperty\s+hklm:)\b"
)
_ELEVATED_INVOKE_PATTERN = re.compile(
    r"(?i)\b(sudo|start-process\s+.*-verb\s+runas|runas\b|su\b)"
)
_EXEC_POLICY_PATTERN = re.compile(
    r"(?i)\bset-executionpolicy\b"
)
_DYNAMIC_EXEC_PATTERN = re.compile(
    r"(?i)(\b(invoke-expression|iex)\b|curl\s*\||\birm\s*\|\s*iex\b|\biwr\s*\|\s*iex\b)"
)
_SYSTEM_POWER_PATTERN = re.compile(
    r"(?i)\b(shutdown|restart-computer|stop-computer)\b"
)
_NETWORK_CONFIG_PATTERN = re.compile(
    r"(?i)\b(netsh|iptables|ufw)\b"
)
_PACKAGE_INSTALL_PATTERN = re.compile(
    r"(?i)\b(winget\s+install|choco\s+install|pip\s+install|npm\s+(i|install)\s+-g)\b"
)
_DOWNLOAD_CMD_PATTERN = re.compile(
    r"(?i)\b(invoke-webrequest|iwr|curl|wget|start-bitstransfer)\b"
)
_EXECUTABLE_EXT_PATTERN = re.compile(
    r"(?i)\.(exe|msi|bat|cmd|ps1|vbs|js|sh|appimage|deb|rpm)\b"
)
_READ_INSPECT_PATTERN = re.compile(
    r"(?i)^\s*(?:"
    r"get-childitem|gci|dir|ls|"
    r"get-content|gc|cat|type|head|tail|"
    r"get-process|gps|ps|"
    r"get-service|gsv|"
    r"git\s+(?:status|diff|log|show|branch|remote|config)|"
    r"whoami|hostname|pwd|get-location|gl|"
    r"echo|write-output|"
    r"select-string|sls|grep|findstr|"
    r"where|which|test-path"
    r")\b"
)
_WRITE_CMD_PATTERN = re.compile(
    r"(?i)^\s*(?:"
    r"new-item|ni|mkdir|md|touch|"
    r"set-content|sc|add-content|ac|out-file|"
    r"copy-item|cpi|copy|cp|"
    r"move-item|mi|move|mv"
    r")\b"
)
_EXEC_CMD_PATTERN = re.compile(
    r"(?i)^\s*(?:"
    r"python|python3|py|node|npm|npx|deno|pnpm|yarn|cargo|go|dotnet|java|"
    r"\.[/\\]|[a-z0-9_.-]+\.(?:exe|bat|cmd|ps1|sh|py)"
    r")\b"
)


def _split_command_pipeline(cmd_str: str) -> List[str]:
    """Split chained or piped commands into segments."""
    parts = re.split(r"(?:&&|\|\||;|\||\n)", cmd_str)
    return [p.strip() for p in parts if p.strip()]


def classify_command(cmd_str: str, cwd: Optional[str] = None) -> Risk:
    """Analyze a PowerShell or bash/cmd command line and assess risk."""
    risk = Risk()
    risk.level = RiskLevel.LOW

    segments = _split_command_pipeline(cmd_str)
    highest_level = RiskLevel.LOW

    def raise_level(new_level: str):
        nonlocal highest_level
        levels = [RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL]
        if levels.index(new_level) > levels.index(highest_level):
            highest_level = new_level

    # Check for Never-list patterns
    if _DISK_DESTRUCTIVE_PATTERN.search(cmd_str):
        risk.classes.update({RiskClass.DELETE, RiskClass.ELEVATED})
        risk.is_never = True
        risk.reasons.append("Destructive disk operation (format/diskpart/mkfs)")
        raise_level(RiskLevel.CRITICAL)

    # Wiping entire system or drive root
    if _NEVER_DELETE_PATTERN.search(cmd_str) or re.search(r"(?i)(remove-item|rm|del)\s+.*([a-z]:\\|c:\\windows|\/\*|\/system)", cmd_str):
        risk.classes.update({RiskClass.DELETE, RiskClass.ELEVATED})
        risk.is_never = True
        risk.reasons.append("Recursive deletion targeting system directory or drive root")
        raise_level(RiskLevel.CRITICAL)

    for seg in segments:
        # Delete detection
        if _DELETE_CMD_PATTERN.search(seg):
            risk.classes.add(RiskClass.DELETE)
            risk.reasons.append(f"File or directory deletion command in segment: '{seg[:40]}'")
            raise_level(RiskLevel.HIGH)

        # Process termination
        if _PROCESS_KILL_PATTERN.search(seg):
            risk.classes.add(RiskClass.PROCESS)
            risk.reasons.append(f"Process termination command: '{seg[:40]}'")
            raise_level(RiskLevel.HIGH)

        # Elevated commands
        if _ELEVATED_INVOKE_PATTERN.search(seg):
            risk.classes.add(RiskClass.ELEVATED)
            risk.reasons.append(f"Privilege escalation command: '{seg[:40]}'")
            raise_level(RiskLevel.CRITICAL)

        # Execution policy changes
        if _EXEC_POLICY_PATTERN.search(seg):
            risk.classes.add(RiskClass.ELEVATED)
            risk.reasons.append("Execution policy modification command")
            raise_level(RiskLevel.CRITICAL)

        # Dynamic execution (iex / curl|sh)
        if _DYNAMIC_EXEC_PATTERN.search(seg):
            risk.classes.update({RiskClass.EXECUTE, RiskClass.NETWORK, RiskClass.ELEVATED})
            risk.reasons.append("Dynamic script download and immediate execution pipeline")
            raise_level(RiskLevel.CRITICAL)

        # System shutdown/reboot
        if _SYSTEM_POWER_PATTERN.search(seg):
            risk.classes.add(RiskClass.PROCESS)
            risk.reasons.append("System reboot or shutdown command")
            raise_level(RiskLevel.CRITICAL)

        # Registry mutation
        if _REGISTRY_MUTATE_PATTERN.search(seg):
            risk.classes.add(RiskClass.ELEVATED)
            risk.reasons.append("Registry modification command")
            raise_level(RiskLevel.HIGH)

        # Network config
        if _NETWORK_CONFIG_PATTERN.search(seg):
            risk.classes.update({RiskClass.NETWORK, RiskClass.ELEVATED})
            risk.reasons.append("System network configuration command")
            raise_level(RiskLevel.HIGH)

        # Package installs
        if _PACKAGE_INSTALL_PATTERN.search(seg):
            risk.classes.add(RiskClass.EXECUTE)
            risk.reasons.append("Package or module installation command")
            raise_level(RiskLevel.HIGH)

        # Downloads
        if _DOWNLOAD_CMD_PATTERN.search(seg):
            risk.classes.add(RiskClass.NETWORK)
            if _EXECUTABLE_EXT_PATTERN.search(seg):
                risk.classes.add(RiskClass.EXECUTE)
                risk.reasons.append("Download of binary executable or script file")
                raise_level(RiskLevel.HIGH)
            else:
                risk.reasons.append("Network download command")
                raise_level(RiskLevel.MEDIUM)

        # Redirection / writing via shell
        if re.search(r"(>>|>|\bout-file\b|\bset-content\b|\badd-content\b)", seg, re.IGNORECASE):
            risk.classes.add(RiskClass.WRITE)
            risk.reasons.append("File redirection / write in shell")
            raise_level(RiskLevel.MEDIUM)

        # Write commands
        if _WRITE_CMD_PATTERN.search(seg):
            risk.classes.add(RiskClass.WRITE)
            risk.reasons.append("File modification / creation command")
            raise_level(RiskLevel.MEDIUM)

        # Executable commands / scripts
        if _EXEC_CMD_PATTERN.search(seg) or _EXECUTABLE_EXT_PATTERN.search(seg):
            risk.classes.add(RiskClass.EXECUTE)
            if not risk.reasons:
                risk.reasons.append("Execution of binary or script file")
            raise_level(RiskLevel.HIGH)

        # Read / inspection commands
        if _READ_INSPECT_PATTERN.search(seg):
            risk.classes.add(RiskClass.READ)

    if not risk.classes:
        # Default fallback
        risk.classes.add(RiskClass.EXECUTE)
        risk.reasons.append("General terminal command")

    risk.level = highest_level
    if not risk.reasons:
        risk.reasons.append("Terminal command execution")
    return risk


# ---------------------------------------------------------------------------
# General Tool Classifier
# ---------------------------------------------------------------------------

def classify(
    tool_name: str,
    args: Dict[str, Any],
    ctx: Optional[Dict[str, Any]] = None,
) -> Risk:
    """Classify any tool invocation by risk classes, level, affected paths, and never-list."""
    t_name = str(tool_name).strip().lower()
    ctx = ctx or {}
    base_cwd = ctx.get("cwd") or os.getcwd()
    risk = Risk()

    # Creating code changes the tool registry and always requires an explicit
    # user decision in auto_safe mode.
    if t_name == "create_tool":
        risk.classes.update({RiskClass.WRITE, RiskClass.EXECUTE})
        risk.level = RiskLevel.HIGH
        risk.reasons.append("Create or modify a registered tool")
        return risk

    if t_name in {"drive_find", "find_drive_folders"}:
        risk.classes.update({RiskClass.READ, RiskClass.NETWORK})
        risk.level = RiskLevel.LOW
        risk.reasons.append("Search Google Drive folders" if t_name == "find_drive_folders" else "Search Google Drive")
        return risk

    if t_name in {"drive_download", "download_export_drive_file"}:
        from backend.runtime.desktop import desktop_alias

        argument = "destination_dir" if t_name == "drive_download" else "destination_path"
        destination = str(args.get(argument) or "")
        try:
            path = (desktop_alias(destination) or resolve_path(destination, base_cwd)) if destination else None
        except (ValueError, OSError) as exc:
            risk.classes.add(RiskClass.WRITE)
            risk.level = RiskLevel.HIGH
            risk.is_never = True
            risk.reasons.append(str(exc))
            return risk
        risk.classes.update({RiskClass.WRITE, RiskClass.NETWORK})
        if path:
            risk.paths.append(str(path))
            allowed = any(is_path_inside(path, root) for root in get_allowed_roots())
            risk.level = RiskLevel.MEDIUM if allowed else RiskLevel.HIGH
            risk.reasons.append(f"Download Drive files to {path}")
        else:
            risk.level = RiskLevel.HIGH
            risk.reasons.append("Drive download destination is missing")
        return risk

    if t_name == "tasks_manage":
        operation = str(args.get("operation") or "").lower()
        if operation in {"list_lists", "list_tasks"}:
            risk.classes.update({RiskClass.READ, RiskClass.NETWORK})
            risk.level = RiskLevel.LOW
            risk.reasons.append(f"Read Google Tasks ({operation})")
        else:
            risk.classes.update({RiskClass.WRITE, RiskClass.NETWORK})
            risk.level = RiskLevel.HIGH
            risk.reasons.append(f"Modify Google Tasks ({operation})")
        return risk

    # 1. Shell / Terminal commands
    if t_name in ("execute_command", "terminal_run", "run_shell", "start_process"):
        cmd_str = str(args.get("command") or args.get("cmd") or "")
        return classify_command(cmd_str, cwd=base_cwd)

    # 2. Filesystem Read tools
    if t_name in ("read_file", "list_dir", "file_info", "search_files", "list_workspace_files", "get_file_contents",
                  "machine_list_dir", "machine_file_info"):
        risk.classes.add(RiskClass.READ)
        risk.level = RiskLevel.LOW
        p_str = str(args.get("file_path") or args.get("path") or args.get("dir_path") or ".")
        resolved = resolve_path(p_str, base_cwd)
        risk.paths.append(str(resolved))
        is_crit, reason = is_critical_system_path(resolved)
        if is_crit:
            risk.classes.add(RiskClass.SECRET)
            risk.level = RiskLevel.MEDIUM
            risk.reasons.append(f"Read from critical path ({reason}): {resolved}")
        else:
            risk.reasons.append(f"Read file/directory: {resolved}")
        return risk

    # 3. Filesystem Write tools
    if t_name in ("write_file", "edit_file", "make_dir", "create_directory", "machine_make_dir"):
        risk.classes.add(RiskClass.WRITE)
        p_str = str(args.get("file_path") or args.get("path") or args.get("directory_path") or "")
        resolved = resolve_path(p_str, base_cwd)
        risk.paths.append(str(resolved))
        is_crit, reason = is_critical_system_path(resolved)
        if is_crit:
            risk.classes.add(RiskClass.ELEVATED)
            risk.level = RiskLevel.CRITICAL
            risk.reasons.append(f"Write to critical system path ({reason}): {resolved}")
        else:
            # Check if inside allowed roots
            allowed = any(is_path_inside(resolved, root) for root in get_allowed_roots())
            if allowed:
                risk.level = RiskLevel.LOW
                risk.reasons.append(f"Write inside allowed root: {resolved}")
            else:
                risk.level = RiskLevel.HIGH
                risk.reasons.append(f"Write outside allowed roots: {resolved}")
        return risk

    # 4. Filesystem Move / Copy tools
    if t_name in ("move_path", "copy_path", "machine_move_path"):
        src = resolve_path(str(args.get("source") or args.get("src") or ""), base_cwd)
        dest = resolve_path(str(args.get("destination") or args.get("dst") or ""), base_cwd)
        risk.paths.extend([str(src), str(dest)])
        if t_name in ("move_path", "machine_move_path"):
            risk.classes.update({RiskClass.DELETE, RiskClass.WRITE})
        else:
            risk.classes.add(RiskClass.WRITE)

        is_crit_src, src_reason = is_critical_system_path(src)
        is_crit_dst, dst_reason = is_critical_system_path(dest)
        if is_crit_src or is_crit_dst:
            risk.classes.add(RiskClass.ELEVATED)
            risk.level = RiskLevel.CRITICAL
            risk.reasons.append(f"Path operation involving critical system directory: {src_reason or dst_reason}")
        else:
            allowed = any(is_path_inside(dest, root) for root in get_allowed_roots())
            if allowed:
                risk.level = RiskLevel.MEDIUM if t_name == "move_path" else RiskLevel.LOW
                risk.reasons.append(f"{t_name} inside allowed roots")
            else:
                risk.level = RiskLevel.HIGH
                risk.reasons.append(f"{t_name} target outside allowed roots: {dest}")
        return risk

    # 5. Filesystem Delete tools
    if t_name in ("delete_path", "delete_file", "delete_tool", "delete_restore_drive_file", "delete_drive_files", "delete_tasks"):
        risk.classes.add(RiskClass.DELETE)
        p_str = str(args.get("path") or args.get("file_path") or args.get("file_id") or "")
        resolved = resolve_path(p_str, base_cwd) if p_str else None
        if resolved:
            risk.paths.append(str(resolved))
            is_crit, reason = is_critical_system_path(resolved)
            if is_crit:
                risk.classes.add(RiskClass.ELEVATED)
                risk.level = RiskLevel.CRITICAL
                risk.is_never = True
                risk.reasons.append(f"Deletion targeting critical system path ({reason}): {resolved}")
                return risk

        risk.level = RiskLevel.HIGH
        risk.reasons.append(f"Delete file or resource: {p_str}")
        return risk

    # 6. Process management tools
    if t_name in ("process_stop", "stop_process"):
        risk.classes.add(RiskClass.PROCESS)
        risk.level = RiskLevel.HIGH
        risk.reasons.append(f"Terminate process: PID {args.get('pid') or args.get('name')}")
        return risk

    if t_name in ("process_list", "system_info", "list_installed_apps"):
        risk.classes.add(RiskClass.READ)
        risk.level = RiskLevel.LOW
        risk.reasons.append(f"System status inspection ({t_name})")
        return risk

    if t_name in ("open_app", "open_path"):
        risk.classes.add(RiskClass.EXECUTE)
        risk.level = RiskLevel.MEDIUM
        risk.reasons.append(f"Launch application or open path: {args.get('path') or args.get('app_name')}")
        return risk

    # 7. Browser actions (Phase 3)
    if t_name.startswith("browser_"):
        if t_name in (
            "browser_open",
            "browser_navigate",
            "browser_get_text",
            "browser_screenshot",
            "browser_close",
            "browser_tabs",
            "browser_extract",
        ):
            risk.classes.add(RiskClass.READ)
            risk.level = RiskLevel.LOW
            risk.reasons.append(f"Browser navigation or inspection: {t_name}")
        elif t_name in ("browser_type", "browser_click", "browser_select"):
            risk.classes.add(RiskClass.WRITE)
            risk.level = RiskLevel.LOW
            risk.reasons.append(f"Interactive browser input: {t_name}")
        elif t_name == "browser_evaluate":
            risk.classes.add(RiskClass.EXECUTE)
            risk.level = RiskLevel.MEDIUM
            risk.reasons.append("Browser JavaScript execution")
        elif t_name == "browser_download":
            url = str(args.get("url") or "")
            if _EXECUTABLE_EXT_PATTERN.search(url):
                risk.classes.update({RiskClass.NETWORK, RiskClass.EXECUTE})
                risk.level = RiskLevel.HIGH
                risk.reasons.append(f"Browser download of executable/script: {url}")
            else:
                risk.classes.add(RiskClass.NETWORK)
                risk.level = RiskLevel.MEDIUM
                risk.reasons.append(f"Browser download from {url}")
        else:
            risk.classes.add(RiskClass.NETWORK)
            risk.level = RiskLevel.MEDIUM
            risk.reasons.append(f"Browser action: {t_name}")
        return risk
        return risk

    # 8. Blackboard & Coordination tools
    if t_name in ("bb_read", "bb_list", "finish", "ask_user", "search_tools", "finish_step", "ask_agent"):
        risk.classes.add(RiskClass.READ)
        risk.level = RiskLevel.LOW
        risk.reasons.append(f"Safe internal coordinator tool: {t_name}")
        return risk

    if t_name in ("bb_write", "submit_plan", "update_plan"):
        risk.classes.add(RiskClass.WRITE)
        risk.level = RiskLevel.LOW
        risk.reasons.append(f"Internal coordination state write: {t_name}")
        return risk

    # 9. Email tools
    if "send_email" in t_name or "gmail_send" in t_name:
        risk.classes.update({RiskClass.NETWORK, RiskClass.WRITE})
        risk.level = RiskLevel.HIGH
        risk.reasons.append(f"Send outbound email to {args.get('to')}")
        return risk

    # Default fallback
    risk.classes.add(RiskClass.UNKNOWN)
    risk.level = RiskLevel.MEDIUM
    risk.reasons.append(f"Unclassified generic tool: {tool_name}")
    return risk


# ---------------------------------------------------------------------------
# Decision Logic (Trust Mode + Policy Rules + Never-list)
# ---------------------------------------------------------------------------

def decide(
    tool_name: str,
    args: Dict[str, Any],
    risk: Risk,
    ctx: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    """
    Decide whether to ALLOW, ASK, or DENY a tool call.
    Returns (decision, decided_by).
    """
    ctx = ctx or {}
    run_id = ctx.get("run_id") or ""
    is_remote = ctx.get("is_remote", False)

    # 1. Never-list is an absolute DENY in all trust modes
    if risk.is_never:
        return Decision.DENY, DecidedBy.NEVER_LIST

    # 2. Check persistent permission rules from database
    trust_mode = get_remote_trust_mode() if is_remote else get_trust_mode()
    if str(tool_name).strip().lower() == "create_tool" and trust_mode == "auto_safe":
        return Decision.ASK, DecidedBy.POLICY

    rule_decision = match_permission_rule(tool_name, args, run_id=run_id)
    if rule_decision:
        return rule_decision, DecidedBy.RULE

    # 3. Determine active trust mode
    # 4. full_access trust mode: allow anything not on never-list
    if trust_mode == "full_access":
        return Decision.ALLOW, DecidedBy.POLICY

    # 5. ask_all trust mode: ASK on anything except pure READ inside allowed roots
    if trust_mode == "ask_all":
        if risk.classes == {RiskClass.READ} and risk.level == RiskLevel.LOW:
            return Decision.ALLOW, DecidedBy.POLICY
        return Decision.ASK, DecidedBy.POLICY

    # 6. auto_safe trust mode (default)
    # Critical risk -> always ASK
    if risk.level == RiskLevel.CRITICAL:
        return Decision.ASK, DecidedBy.POLICY

    # High risk -> always ASK
    if risk.level == RiskLevel.HIGH:
        return Decision.ASK, DecidedBy.POLICY

    # Deletion or Process kill -> always ASK
    if RiskClass.DELETE in risk.classes or RiskClass.PROCESS in risk.classes:
        return Decision.ASK, DecidedBy.POLICY

    # Browser DOM inputs and coordinator writes at LOW level are auto-allowed
    if (tool_name.startswith("browser_") or tool_name in ("bb_write", "submit_plan", "update_plan")) and risk.level == RiskLevel.LOW:
        return Decision.ALLOW, DecidedBy.POLICY

    # Write outside allowed roots -> ASK
    if RiskClass.WRITE in risk.classes:
        allowed_roots = get_allowed_roots()
        check_paths = (
            [Path(p) for p in risk.paths]
            if risk.paths
            else [Path(ctx.get("cwd") or os.getcwd()).resolve()]
        )
        all_inside = all(
            any(is_path_inside(p, r) for r in allowed_roots)
            for p in check_paths
        )
        if not all_inside:
            return Decision.ASK, DecidedBy.POLICY

    # Desktop control -> ASK
    if RiskClass.DESKTOP in risk.classes:
        return Decision.ASK, DecidedBy.POLICY

    # Read and Low/Medium within policy -> ALLOW
    return Decision.ALLOW, DecidedBy.POLICY


# ---------------------------------------------------------------------------
# Database Schema & Persistent Rules
# ---------------------------------------------------------------------------

def _get_db_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    from backend.agent.brain_langchain.api_manager.sqlite_logger import get_db_connection
    return get_db_connection(db_path)


def ensure_permissions_schema(db_path: Optional[str] = None) -> None:
    """Ensure permission_rules and tool_audit tables exist."""
    with _get_db_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS permission_rules (
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL,         -- 'run' | 'always'
                tool TEXT NOT NULL,          -- tool name or '*'
                pattern TEXT NOT NULL,       -- command pattern / glob or '*'
                decision TEXT NOT NULL,      -- 'allow' | 'deny'
                run_id TEXT,                 -- specific run_id if scope='run'
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tool_audit (
                id TEXT PRIMARY KEY,
                run_id TEXT,
                step_id TEXT,
                agent_id TEXT,
                tool TEXT NOT NULL,
                args_json_redacted TEXT,
                risk_json TEXT,
                decision TEXT NOT NULL,
                decided_by TEXT NOT NULL,
                result_status TEXT,          -- 'success' | 'failed' | 'denied'
                duration_ms REAL,
                undo_id TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def save_permission_rule(
    scope: str,
    tool: str,
    pattern: str,
    decision: str,
    run_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> str:
    rule_id = uuid4().hex
    ensure_permissions_schema(db_path)
    with _get_db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO permission_rules (id, scope, tool, pattern, decision, run_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (rule_id, scope, tool, pattern, decision.upper(), run_id),
        )
        conn.commit()
    return rule_id


def add_rule(
    scope: str = "always",
    agent_id: Optional[str] = None,
    tool: Optional[str] = None,
    risk_class: Optional[str] = None,
    action: str = "allow",
    reason: Optional[str] = None,
    run_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> str:
    """Convenience helper to insert a rule into permission_rules."""
    pattern = risk_class or "*"
    target_tool = tool or "*"
    return save_permission_rule(
        scope=scope,
        tool=target_tool,
        pattern=pattern,
        decision=action,
        run_id=run_id,
        db_path=db_path,
    )


def list_rules(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """List all stored permission rules."""
    ensure_permissions_schema(db_path)
    with _get_db_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, scope, tool, pattern, decision, run_id, created_at FROM permission_rules ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def revoke_rule(rule_id: str, db_path: Optional[str] = None) -> bool:
    """Revoke/delete a permission rule by id."""
    ensure_permissions_schema(db_path)
    with _get_db_connection(db_path) as conn:
        cursor = conn.execute("DELETE FROM permission_rules WHERE id = ?", (str(rule_id),))
        conn.commit()
        return cursor.rowcount > 0


def match_permission_rule(
    tool_name: str,
    args: Dict[str, Any],
    run_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Optional[str]:
    """Check if an existing rule in permission_rules matches this call."""
    ensure_permissions_schema(db_path)
    cmd_or_path = str(args.get("command") or args.get("file_path") or args.get("path") or "")
    with _get_db_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT scope, tool, pattern, decision, run_id FROM permission_rules ORDER BY created_at DESC"
        ).fetchall()
        for r in rows:
            scope = r["scope"]
            rule_tool = r["tool"]
            pattern = r["pattern"]
            decision = r["decision"]
            rule_run_id = r["run_id"]

            if scope == "run" and run_id and rule_run_id != run_id:
                continue

            # Tool match
            if rule_tool != "*" and rule_tool != tool_name:
                continue

            # Pattern match
            if pattern == "*" or fnmatch.fnmatch(cmd_or_path, pattern):
                return decision
    return None


def log_tool_audit(
    run_id: Optional[str],
    step_id: Optional[str],
    agent_id: Optional[str],
    tool: str,
    args: Dict[str, Any],
    risk: Risk,
    decision: str,
    decided_by: str,
    result_status: str,
    duration_ms: Optional[float] = None,
    undo_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> str:
    """Record a tool execution audit entry with redacted arguments."""
    audit_id = uuid4().hex
    ensure_permissions_schema(db_path)
    redacted_args = redact_secrets(args)
    with _get_db_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO tool_audit (
                id, run_id, step_id, agent_id, tool,
                args_json_redacted, risk_json, decision, decided_by,
                result_status, duration_ms, undo_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                run_id,
                step_id,
                agent_id,
                tool,
                json.dumps(redacted_args, ensure_ascii=False),
                json.dumps(risk.to_dict(), ensure_ascii=False),
                decision,
                decided_by,
                result_status,
                duration_ms,
                undo_id,
            ),
        )
        conn.commit()
    return audit_id


# ---------------------------------------------------------------------------
# Undo Points System
# ---------------------------------------------------------------------------

UNDO_ROOT_DIR = Path(os.environ.get("ARYA_UNDO_DIR", "data/undo"))


def create_undo_snapshot(
    run_id: str,
    paths: List[str],
    max_size_bytes: int = DEFAULT_MAX_UNDO_SIZE_BYTES,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Snapshot target files or directories before destructive changes.
    Returns (undo_id, warning_error).
    If a target exceeds max_size_bytes, returns (None, warning_message).
    """
    existing_paths = [Path(p) for p in paths if Path(p).exists()]
    if not existing_paths:
        return None, None

    # Calculate total size
    total_size = 0
    for p in existing_paths:
        if p.is_file():
            total_size += p.stat().st_size
        elif p.is_dir():
            for root, _, files in os.walk(p):
                for f in files:
                    total_size += (Path(root) / f).stat().st_size

    if total_size > max_size_bytes:
        mb = round(total_size / (1024 * 1024), 1)
        cap_mb = round(max_size_bytes / (1024 * 1024), 1)
        return None, f"Target size ({mb} MB) exceeds safe undo cap ({cap_mb} MB); cannot create undo point"

    undo_id = uuid4().hex
    seq = int(time.time() * 1000)
    target_dir = UNDO_ROOT_DIR / (run_id or "general") / f"{seq}_{undo_id}"
    target_dir.mkdir(parents=True, exist_ok=True)

    metadata: List[Dict[str, Any]] = []

    for idx, p in enumerate(existing_paths):
        orig_str = str(p.resolve())
        if p.is_file():
            dest = target_dir / f"file_{idx}_{p.name}"
            shutil.copy2(p, dest)
            metadata.append({
                "original_path": orig_str,
                "backup_path": str(dest),
                "is_dir": False,
            })
        elif p.is_dir():
            dest_zip = target_dir / f"dir_{idx}_{p.name}.zip"
            with zipfile.ZipFile(dest_zip, "w", zipfile.ZIP_DEFLATED) as zf:
                for root, _, files in os.walk(p):
                    for f in files:
                        full_f = Path(root) / f
                        rel_f = full_f.relative_to(p)
                        zf.write(full_f, rel_f)
            metadata.append({
                "original_path": orig_str,
                "backup_path": str(dest_zip),
                "is_dir": True,
            })

    meta_file = target_dir / "undo_meta.json"
    meta_payload = {
        "undo_id": undo_id,
        "run_id": run_id,
        "created_at": time.time(),
        "entries": metadata,
    }
    meta_file.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")
    return undo_id, None


def list_undo_snapshots(limit: int = 50) -> List[Dict[str, Any]]:
    """List recent undo snapshots ordered from newest to oldest."""
    results: List[Dict[str, Any]] = []
    if not UNDO_ROOT_DIR.exists():
        return results

    for root, _, files in os.walk(UNDO_ROOT_DIR):
        if "undo_meta.json" in files:
            try:
                meta_path = Path(root) / "undo_meta.json"
                raw = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    results.append({
                        "undo_id": raw.get("undo_id"),
                        "run_id": raw.get("run_id"),
                        "created_at": raw.get("created_at"),
                        "count": len(raw.get("entries", [])),
                        "path": str(root),
                    })
                elif isinstance(raw, list):
                    results.append({
                        "undo_id": Path(root).name,
                        "run_id": Path(root).parent.name,
                        "created_at": meta_path.stat().st_mtime,
                        "count": len(raw),
                        "path": str(root),
                    })
            except Exception:
                continue

    results.sort(key=lambda x: x.get("created_at") or 0.0, reverse=True)
    return results[:limit]


def restore_undo(undo_id_or_path: str) -> Dict[str, Any]:
    """Restore a previously snapshotted undo point."""
    found_meta: Optional[Path] = None
    target_str = str(undo_id_or_path).strip()

    if Path(target_str).is_dir():
        cand = Path(target_str) / "undo_meta.json"
        if cand.exists():
            found_meta = cand

    if not found_meta and UNDO_ROOT_DIR.exists():
        for root, _, files in os.walk(UNDO_ROOT_DIR):
            if "undo_meta.json" in files:
                meta_path = Path(root) / "undo_meta.json"
                try:
                    raw = json.loads(meta_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and raw.get("undo_id") == target_str:
                        found_meta = meta_path
                        break
                    elif target_str in root:
                        found_meta = meta_path
                        break
                except Exception:
                    continue

    if not found_meta or not found_meta.exists():
        return {"success": False, "error": f"Undo point not found: {undo_id_or_path}"}

    try:
        raw_data = json.loads(found_meta.read_text(encoding="utf-8"))
        entries = raw_data.get("entries", raw_data) if isinstance(raw_data, dict) else raw_data
        restored = []
        for entry in entries:
            orig = Path(entry["original_path"])
            backup = Path(entry["backup_path"])
            is_dir = entry["is_dir"]
            if not backup.exists():
                continue

            if is_dir:
                if orig.exists():
                    shutil.rmtree(orig)
                orig.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(backup, "r") as zf:
                    zf.extractall(orig)
            else:
                orig.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup, orig)
            restored.append(str(orig))

        return {"success": True, "restored_paths": restored}
    except Exception as exc:
        return {"success": False, "error": f"Failed restoring undo point: {exc}"}


# ---------------------------------------------------------------------------
# Approval Broker (Thread-Safe Approval Flow)
# ---------------------------------------------------------------------------

@dataclass
class ApprovalRequest:
    id: str
    run_id: str
    step_id: str
    agent_id: str
    tool: str
    exact_command_or_args: Dict[str, Any]
    cwd: str
    risk: Risk
    created_at: float = field(default_factory=time.time)
    event: threading.Event = field(default_factory=threading.Event)
    decision: Optional[str] = None
    note: Optional[str] = None


class ApprovalBroker:
    """Thread-safe broker for interactive permission approvals."""

    _instance: Optional[ApprovalBroker] = None
    _lock = threading.Lock()

    def __init__(self):
        self._pending: Dict[str, ApprovalRequest] = {}
        self._req_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> ApprovalBroker:
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def create_request(
        self,
        run_id: str,
        step_id: str,
        agent_id: str,
        tool: str,
        exact_command_or_args: Dict[str, Any],
        cwd: str,
        risk: Risk,
    ) -> ApprovalRequest:
        req_id = uuid4().hex
        req = ApprovalRequest(
            id=req_id,
            run_id=run_id,
            step_id=step_id,
            agent_id=agent_id,
            tool=tool,
            exact_command_or_args=redact_secrets(exact_command_or_args),
            cwd=cwd,
            risk=risk,
        )
        with self._req_lock:
            self._pending[req_id] = req
        return req

    def await_decision(self, req: ApprovalRequest, timeout_seconds: Optional[int] = None) -> Tuple[str, str]:
        """
        Block waiting for user resolution or timeout.
        Returns (decision, decided_by):
          decision: 'allow' | 'deny'
          decided_by: 'user' | 'timeout'
        """
        timeout = timeout_seconds if timeout_seconds is not None else get_approval_timeout_seconds()
        flag = req.event.wait(timeout=timeout)
        with self._req_lock:
            self._pending.pop(req.id, None)

        if not flag or req.decision is None:
            return Decision.DENY, DecidedBy.TIMEOUT

        dec = req.decision.lower()
        if "allow" in dec:
            return Decision.ALLOW, DecidedBy.USER
        return Decision.DENY, DecidedBy.USER

    def resolve(
        self,
        req_id: str,
        decision: str,
        note: Optional[str] = None,
    ) -> bool:
        """
        Resolve pending approval.
        decision: 'allow_once' | 'allow_run' | 'allow_always' | 'deny'
        """
        with self._req_lock:
            req = self._pending.get(req_id)
            if not req:
                return False

            req.decision = decision
            req.note = note

            # If user selected allow_run or allow_always, persist rule
            if decision == "allow_run" and req.run_id:
                save_permission_rule(
                    scope="run",
                    tool=req.tool,
                    pattern="*",
                    decision="ALLOW",
                    run_id=req.run_id,
                )
            elif decision == "allow_always":
                save_permission_rule(
                    scope="always",
                    tool=req.tool,
                    pattern="*",
                    decision="ALLOW",
                )

            req.event.set()
            return True

    def list_pending(self) -> List[Dict[str, Any]]:
        with self._req_lock:
            return [
                {
                    "id": r.id,
                    "run_id": r.run_id,
                    "step_id": r.step_id,
                    "agent_id": r.agent_id,
                    "tool": r.tool,
                    "command_or_args": r.exact_command_or_args,
                    "cwd": r.cwd,
                    "risk": r.risk.to_dict(),
                    "created_at": r.created_at,
                }
                for r in self._pending.values()
            ]
