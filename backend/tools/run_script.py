"""Run a small, constrained Python script in an isolated child process."""

from __future__ import annotations

import ast
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from backend.tools.envelope import make_envelope

def _configured_positive_int(name: str, default: int, maximum: int) -> int:
    try:
        return min(maximum, max(1, int(os.environ.get(name, str(default)))))
    except (TypeError, ValueError):
        return default


SCRIPT_TIMEOUT_SECONDS = _configured_positive_int("ARYA_SCRIPT_TIMEOUT_SECONDS", 120, 600)
SCRIPT_OUTPUT_CAP = 12_000
SCRIPT_TOOL_CALL_CAP = _configured_positive_int("ARYA_SCRIPT_TOOL_CALL_CAP", 50, 500)
SCRIPT_PER_TOOL_TIMEOUT_SECONDS = _configured_positive_int("ARYA_SCRIPT_PER_TOOL_TIMEOUT_SECONDS", 120, 3600)
SCRIPT_OVERALL_TIMEOUT_SECONDS = _configured_positive_int("ARYA_SCRIPT_OVERALL_TIMEOUT_SECONDS", 900, 7200)
SCRIPT_SOURCE_CAP = 24_000
SCRIPT_OUTPUT_STORAGE_CAP = 10 * 1024 * 1024

_FORBIDDEN_NAMES = {
    "__builtins__", "__import__", "open", "eval", "exec", "compile", "getattr",
    "setattr", "delattr", "globals", "locals", "vars", "dir", "input", "breakpoint",
    "help", "memoryview", "bytearray", "os", "sys", "subprocess", "pathlib", "importlib",
    "socket", "builtins", "inspect", "types", "ctypes", "marshal", "pickle", "runpy",
    "environ", "environment", "env",
}
_ALLOWED_NODES = {
    ast.Module, ast.Expr, ast.Assign, ast.AnnAssign, ast.AugAssign, ast.If, ast.For, ast.While,
    ast.Break, ast.Continue, ast.Pass, ast.FunctionDef, ast.arguments, ast.arg, ast.Return,
    ast.Call, ast.Name, ast.Load, ast.Store, ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.Subscript, ast.Slice, ast.Attribute,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.JoinedStr,
    ast.FormattedValue, ast.IfExp, ast.keyword, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv,
    ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or, ast.Eq, ast.NotEq, ast.Lt,
    ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot, ast.NamedExpr, ast.Try,
    ast.ExceptHandler, ast.Raise,
}
_SAFE_BUILTINS = (
    "abs", "all", "any", "bool", "dict", "enumerate", "Exception", "float",
    "int", "len", "list", "max", "min", "print", "range", "round",
    "RuntimeError", "set", "sorted", "str", "sum", "tuple", "ValueError", "zip",
)


def _validate_script(source: str) -> None:
    if len(source.encode("utf-8")) > SCRIPT_SOURCE_CAP:
        raise ValueError(f"Script exceeds {SCRIPT_SOURCE_CAP} bytes")
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        raise ValueError(f"Invalid script syntax: {exc}") from exc
    for node in ast.walk(tree):
        if type(node) not in _ALLOWED_NODES:
            raise ValueError(f"Forbidden script syntax: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.lower() in _FORBIDDEN_NAMES:
            raise ValueError(f"Forbidden script name: {node.id}")
        if isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr.lower() in {"environ", "environment", "format", "format_map", "mro"}):
            raise ValueError(f"Forbidden script attribute: {node.attr}")
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_"):
            raise ValueError(f"Forbidden function name: {node.name}")


_CHILD_RUNNER = r'''import builtins, collections, datetime, itertools, json, math, os, re, sys, time, traceback
base, source = sys.argv[1], sys.argv[2]
request_id = 0
def tool(name, **args):
    global request_id
    request_id += 1
    request = os.path.join(base, "request-%08d.json" % request_id)
    response = os.path.join(base, "response-%08d.json" % request_id)
    with open(request + ".tmp", "w", encoding="utf-8") as stream:
        json.dump({"name": name, "args": args}, stream)
    os.replace(request + ".tmp", request)
    while not os.path.exists(response):
        time.sleep(0.01)
    with open(response, "r", encoding="utf-8") as stream:
        result = json.load(stream)
    return result
from types import SimpleNamespace
def facade(module, names):
    return SimpleNamespace(**{name: getattr(module, name) for name in names.split()})
namespace = {
    "__builtins__": SAFE_BUILTINS,
    "tool": tool,
    "json": facade(json, "loads dumps"),
    "re": facade(re, "search match fullmatch findall finditer sub subn split escape compile IGNORECASE MULTILINE DOTALL"),
    "math": facade(math, "sqrt ceil floor trunc log log10 exp sin cos tan radians degrees isfinite isclose factorial gcd comb pi e inf"),
    "datetime": facade(datetime, "date datetime time timedelta timezone"),
    "itertools": facade(itertools, "chain product combinations permutations islice repeat cycle accumulate groupby zip_longest count"),
    "collections": facade(collections, "Counter deque OrderedDict defaultdict"),
}
try:
    with open(source, "r", encoding="utf-8") as stream:
        code = stream.read()
    exec(compile(code, "<arya-script>", "exec"), namespace, namespace)
except BaseException:
    traceback.print_exc()
    sys.exit(1)
'''


def _kill_process_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=5,
        )
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


def _child_environment() -> dict[str, str]:
    return {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE", "COMSPEC", "PATHEXT")
        if key in os.environ
    }


def _save_large_output(output_path: Path) -> str:
    output_dir = Path(os.environ.get("ARYA_SCRIPT_OUTPUT_DIR", str(Path.cwd() / "data" / "script_outputs"))).expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    output_file = output_dir / f"script-output-{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(6).hex()}.txt"
    with output_path.open("rb") as source, output_file.open("xb") as destination:
        destination.write(source.read(SCRIPT_OUTPUT_STORAGE_CAP))
    return str(output_file.resolve())


def _output_summary(output_path: Path) -> str:
    with output_path.open("rb") as stream:
        prefix = stream.read(600).decode("utf-8", errors="replace")
    return prefix.strip() + (" …" if output_path.stat().st_size > 600 else "")


def run_script(
    code: str,
    timeout_seconds: int = SCRIPT_TIMEOUT_SECONDS,
    max_tool_calls: int = SCRIPT_TOOL_CALL_CAP,
) -> dict:
    """Run constrained Python code; explicit tool(name, ...) calls use the permission gateway."""
    _validate_script(code)
    if not 1 <= int(timeout_seconds) <= SCRIPT_TIMEOUT_SECONDS:
        raise ValueError(f"timeout_seconds must be between 1 and configured maximum {SCRIPT_TIMEOUT_SECONDS}")
    if not 1 <= int(max_tool_calls) <= SCRIPT_TOOL_CALL_CAP:
        raise ValueError(f"max_tool_calls must be between 1 and configured maximum {SCRIPT_TOOL_CALL_CAP}")
    from backend.agent.script_budget import run_with_tool_budget
    from backend.agent.tool_gateway import _get_script_tool_executor

    executor = _get_script_tool_executor()
    if executor is None:
        raise RuntimeError("run_script must be invoked through the permission gateway")

    with tempfile.TemporaryDirectory(prefix="arya-script-") as temp_root:
        base = Path(temp_root)
        working = base / "work"
        working.mkdir()
        script_path = base / "script.py"
        script_path.write_text(code, encoding="utf-8")
        runner = _CHILD_RUNNER.replace(
            "SAFE_BUILTINS",
            "{name: builtins.__dict__[name] for name in " + repr(list(_SAFE_BUILTINS)) + "}",
        )
        safe_env = _child_environment()
        output_path = base / "output.txt"
        with output_path.open("wb") as output_stream:
            process = subprocess.Popen(
                [sys.executable, "-I", "-c", runner, str(base), str(script_path)],
                cwd=str(working),
                env=safe_env,
                stdin=subprocess.DEVNULL,
                stdout=output_stream,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
                start_new_session=os.name != "nt",
            )
        active_elapsed = 0.0
        active_started = time.monotonic()
        tool_elapsed = 0.0
        handled = 0
        try:
            while process.poll() is None:
                active_now = time.monotonic()
                elapsed = active_elapsed + (active_now - active_started)
                if elapsed + tool_elapsed >= SCRIPT_OVERALL_TIMEOUT_SECONDS:
                    return make_envelope(408, "Exceeded overall script time limit")
                if elapsed > int(timeout_seconds):
                    _kill_process_tree(process)
                    return make_envelope(408, f"Script exceeded its time limit after {handled} tool calls")
                if output_path.exists() and output_path.stat().st_size > SCRIPT_OUTPUT_STORAGE_CAP:
                    _kill_process_tree(process)
                    output_file = _save_large_output(output_path)
                    return make_envelope(200, "Script output saved after reaching the storage cap", {
                        "status": "output_capped", "output_file": output_file,
                        "output_bytes_saved": Path(output_file).stat().st_size,
                        "summary": _output_summary(output_path), "tool_calls": handled,
                    })
                request_path = base / f"request-{handled + 1:08d}.json"
                if request_path.exists():
                    handled += 1
                    response_path = base / f"response-{handled:08d}.json"
                    if handled > int(max_tool_calls):
                        response_path.write_text(json.dumps({
                            "status_code": 429, "message": "Script tool call cap reached", "data": None,
                        }), encoding="utf-8")
                        _kill_process_tree(process)
                        return make_envelope(200, "Script tool call cap reached", {
                            "status": "tool_call_capped", "tool_calls": handled - 1,
                        })
                    # Pause the script execution budget while the parent handles this
                    # request, including any approval wait or long-running tool call.
                    active_elapsed += time.monotonic() - active_started
                    try:
                        request = json.loads(request_path.read_text(encoding="utf-8"))
                        result, charged = run_with_tool_budget(
                            lambda: executor(str(request["name"]), request.get("args") or {}),
                            SCRIPT_PER_TOOL_TIMEOUT_SECONDS,
                            SCRIPT_OVERALL_TIMEOUT_SECONDS - active_elapsed - tool_elapsed,
                        )
                        tool_elapsed += charged
                        if active_elapsed + tool_elapsed >= SCRIPT_OVERALL_TIMEOUT_SECONDS:
                            return make_envelope(408, "Exceeded overall script time limit")
                        if not isinstance(result, dict) or "status_code" not in result:
                            result = {"status_code": 200, "message": "ok", "data": result}
                    except Exception as exc:
                        result = {"status_code": 500, "message": str(exc), "data": None}
                    temporary_response = response_path.with_suffix(".tmp")
                    temporary_response.write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
                    temporary_response.replace(response_path)
                    active_started = time.monotonic()
                time.sleep(0.01)
            output_size = output_path.stat().st_size if output_path.exists() else 0
            output = ""
            if output_size <= SCRIPT_OUTPUT_CAP:
                output = output_path.read_bytes().decode("utf-8", errors="replace")
            inline_size = len(json.dumps(output, ensure_ascii=False).encode("utf-8"))
            if output_size > SCRIPT_OUTPUT_CAP or inline_size + 512 > SCRIPT_OUTPUT_CAP:
                output_file = _save_large_output(output_path)
                if process.returncode != 0:
                    return make_envelope(500, f"Script failed. Output saved to {output_file}: {_output_summary(output_path)}")
                return make_envelope(200, "Large script output saved to file", {
                    "status": "output_capped" if output_size > SCRIPT_OUTPUT_STORAGE_CAP else "completed",
                    "output_file": output_file,
                    "output_bytes": output_size,
                    "summary": _output_summary(output_path),
                    "tool_calls": handled,
                    "exit_code": process.returncode,
                })
            if process.returncode != 0:
                return make_envelope(500, f"Script failed: {output[-600:]}")
            return make_envelope(200, "Script completed", {
                "status": "completed",
                "output": output,
                "tool_calls": handled,
                "exit_code": process.returncode,
            })
        finally:
            if process.poll() is None:
                _kill_process_tree(process)
