"""Repository-scoped tools for maintaining Arya's own source code."""

import subprocess
from pathlib import Path
from typing import List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_EXTENSIONS = {
    ".bat",
    ".cfg",
    ".css",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".jsx",
    ".md",
    ".ps1",
    ".py",
    ".pyi",
    ".scss",
    ".sh",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".yaml",
    ".yml",
}
IGNORED_DIRECTORIES = {
    ".git",
    ".pytest_cache",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "venv",
}
SENSITIVE_NAMES = {
    "client_secret.json",
    "credentials.json",
    "token_drive.json",
}
SAFE_GIT_COMMANDS = {"branch", "diff", "log", "ls-files", "rev-parse", "show", "status"}
SAFE_PYTHON_MODULES = {
    "compileall",
    "mypy",
    "pytest",
    "pyright",
    "ruff",
    "unittest",
}
SAFE_NPM_SCRIPTS = {"build", "check", "lint", "test", "typecheck"}


def _project_path(path: str) -> Path:
    requested = Path(path).expanduser()
    if not requested.is_absolute():
        requested = PROJECT_ROOT / requested
    resolved = requested.resolve(strict=False)
    if resolved != PROJECT_ROOT and PROJECT_ROOT not in resolved.parents:
        raise ValueError("Path must be inside Arya's project root.")
    if any(part.lower() == ".git" for part in resolved.relative_to(PROJECT_ROOT).parts):
        raise ValueError("Git internals are not accessible through project file tools.")
    return resolved


def _is_sensitive(path: Path) -> bool:
    for part in path.parts:
        name = part.lower()
        if (
            name in SENSITIVE_NAMES
            or name.startswith(".env")
            or "credential" in name
            or name.endswith((".key", ".pem", ".p12", ".pfx"))
        ):
            return True
    return False


def _source_path(path: str) -> Path:
    resolved = _project_path(path)
    if _is_sensitive(resolved):
        raise ValueError("Sensitive environment, credential, and key files are not accessible.")
    if resolved.suffix.lower() not in SOURCE_EXTENSIONS:
        raise ValueError("Only project source, test, and configuration files are supported.")
    return resolved


def _iter_source_files(root: Path, pattern: str = "**/*"):
    for path in root.glob(pattern):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            resolved = _source_path(str(path))
        except (OSError, RuntimeError, ValueError):
            continue
        relative = resolved.relative_to(PROJECT_ROOT)
        if any(part in IGNORED_DIRECTORIES for part in relative.parts[:-1]):
            continue
        yield resolved


def read_project_file(
    file_path: str,
    start_line: Optional[int] = None,
    end_line: Optional[int] = None,
) -> dict:
    """Read an Arya source, test, documentation, or configuration file."""
    try:
        path = _source_path(file_path)
        if not path.is_file():
            return {"success": False, "error": f"File not found: {file_path}"}
        content = path.read_text(encoding="utf-8")
        lines = content.splitlines(keepends=True)
        start = max(0, (start_line - 1) if start_line else 0)
        end = min(len(lines), end_line if end_line else len(lines))
        if start_line is not None or end_line is not None:
            lines = lines[start:end]
        return {
            "success": True,
            "file_path": str(path.relative_to(PROJECT_ROOT)),
            "content": "".join(lines),
            "total_lines": len(content.splitlines()),
        }
    except (OSError, RuntimeError, UnicodeError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


def search_project_code(
    query: str,
    file_pattern: str = "**/*",
    max_results: int = 50,
) -> dict:
    """Search source, tests, documentation, and configuration inside Arya's repository."""
    if not query:
        return {"success": False, "error": "Search query must not be empty."}
    if max_results < 1 or max_results > 200:
        return {"success": False, "error": "max_results must be between 1 and 200."}
    if Path(file_pattern).is_absolute() or ".." in Path(file_pattern).parts:
        return {"success": False, "error": "Search pattern must stay inside the project root."}

    matches = []
    needle = query.casefold()
    try:
        for path in _iter_source_files(PROJECT_ROOT, file_pattern):
            try:
                for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if needle in line.casefold():
                        matches.append({
                            "file_path": str(path.relative_to(PROJECT_ROOT)),
                            "line": line_number,
                            "text": line[:500],
                        })
                        if len(matches) >= max_results:
                            return {"success": True, "matches": matches, "truncated": True}
            except UnicodeError:
                continue
        return {"success": True, "matches": matches, "truncated": False}
    except (OSError, RuntimeError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


def list_project_files(directory: str = ".", max_results: int = 200) -> dict:
    """List project source and configuration files without leaving the repository."""
    if max_results < 1 or max_results > 1000:
        return {"success": False, "error": "max_results must be between 1 and 1000."}
    try:
        root = _project_path(directory)
        if not root.is_dir():
            return {"success": False, "error": f"Directory not found: {directory}"}
        files = []
        for path in _iter_source_files(root):
            files.append(str(path.relative_to(PROJECT_ROOT)))
            if len(files) >= max_results:
                return {"success": True, "files": files, "truncated": True}
        return {"success": True, "files": files, "truncated": False}
    except (OSError, RuntimeError, ValueError) as exc:
        return {"success": False, "error": str(exc)}


def write_project_file(file_path: str, content: str) -> dict:
    """Create or update a source, test, documentation, or configuration file in Arya's repository."""
    try:
        path = _source_path(file_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return {
            "success": True,
            "file_path": str(path.relative_to(PROJECT_ROOT)),
            "bytes_written": len(content.encode("utf-8")),
        }
    except (OSError, RuntimeError, UnicodeError, ValueError) as exc:
        return {"success": False, "error": str(exc), "file_path": file_path}


def replace_project_text(
    file_path: str,
    old_text: str,
    new_text: str,
    replace_all: bool = False,
) -> dict:
    """Replace exact text in a source file inside Arya's repository."""
    if not old_text:
        return {"success": False, "error": "old_text must not be empty."}
    try:
        path = _source_path(file_path)
        content = path.read_text(encoding="utf-8")
        if old_text not in content:
            return {"success": False, "error": "old_text not found in file."}
        count = content.count(old_text) if replace_all else 1
        updated = content.replace(old_text, new_text) if replace_all else content.replace(old_text, new_text, 1)
        path.write_text(updated, encoding="utf-8")
        return {
            "success": True,
            "file_path": str(path.relative_to(PROJECT_ROOT)),
            "replacements": count,
        }
    except (OSError, RuntimeError, UnicodeError, ValueError) as exc:
        return {"success": False, "error": str(exc), "file_path": file_path}


def _validate_project_command(command: List[str]) -> Optional[str]:
    if not command or not all(isinstance(part, str) and part for part in command):
        return "command must be a non-empty list of arguments."

    executable = Path(command[0]).name.lower()
    if executable in {"git", "git.exe"}:
        if len(command) < 2 or command[1].lower() not in SAFE_GIT_COMMANDS:
            return "Only read-only Git inspection commands are available."
        return None
    if executable in {"python", "python.exe", "python3", "python3.exe"}:
        if len(command) < 3 or command[1:2] != ["-m"] or command[2] not in SAFE_PYTHON_MODULES:
            return "Python is limited to approved test, lint, type-check, and compile modules."
        return None
    if executable in {"pytest", "pytest.exe", "ruff", "ruff.exe", "mypy", "mypy.exe", "pyright", "pyright.exe"}:
        return None
    if executable in {"npm", "npm.cmd", "npm.exe"}:
        if len(command) < 2:
            return "npm requires an approved project validation command."
        subcommand = command[1].lower()
        if subcommand == "test":
            return None
        if subcommand == "run" and len(command) >= 3 and command[2].lower() in SAFE_NPM_SCRIPTS:
            return None
    return "Command is outside the approved project test, validation, and read-only Git operations."


def run_project_command(command: List[str], timeout: int = 120) -> dict:
    """Run an approved project validation or read-only Git command at Arya's repository root."""
    error = _validate_project_command(command)
    if error:
        return {"success": False, "error": error}
    if timeout < 1 or timeout > 300:
        return {"success": False, "error": "timeout must be between 1 and 300 seconds."}
    try:
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
        return {
            "success": result.returncode == 0,
            "stdout": result.stdout[:12000],
            "stderr": result.stderr[:12000],
            "return_code": result.returncode,
            "command": command,
            "working_directory": str(PROJECT_ROOT),
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"Command timed out after {timeout} seconds.", "command": command}
    except OSError as exc:
        return {"success": False, "error": str(exc), "command": command}
